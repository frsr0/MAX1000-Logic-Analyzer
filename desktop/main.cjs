const { app, BrowserWindow, dialog } = require('electron');
const { spawn, spawnSync } = require('child_process');
const fs = require('fs');
const http = require('http');
const net = require('net');
const path = require('path');

const APP_NAME = 'OLS Logic Analyzer';
const BACKEND_START_TIMEOUT_MS = 30_000;
let backendProcess = null;
let backendPort = null;
let mainWindow = null;
let isQuitting = false;

const hasSingleInstanceLock = app.requestSingleInstanceLock();
if (!hasSingleInstanceLock) {
  app.quit();
}

app.on('second-instance', () => {
  if (!mainWindow) return;
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.focus();
});

const DEFAULT_PORT = 8765;

// Resolves with `port` (0 = any free port) if it can be bound on loopback,
// otherwise rejects.
function listenOnce(port) {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once('error', reject);
    server.listen(port, '127.0.0.1', () => {
      const { port: bound } = server.address();
      server.close(() => resolve(bound));
    });
  });
}

// A fixed port keeps the MCP URL stable for clients; fall back to a random
// free port when it is taken.
async function findPort(preferred) {
  try {
    return await listenOnce(preferred);
  } catch (error) {
    console.warn(`${APP_NAME}: port ${preferred} is unavailable (${error.code || error.message}); `
      + 'using a random free port, so the fixed MCP URL will not work until it is freed.');
    return listenOnce(0);
  }
}

function preferredPort() {
  const value = Number(process.env.OLS_PORT);
  return Number.isInteger(value) && value >= 1 && value <= 65535 ? value : DEFAULT_PORT;
}

function waitForBackend(port) {
  const deadline = Date.now() + BACKEND_START_TIMEOUT_MS;
  return new Promise((resolve, reject) => {
    const check = () => {
      const request = http.get(
        { hostname: '127.0.0.1', port, path: '/api/status', timeout: 1_000 },
        (response) => {
          response.resume();
          if (response.statusCode && response.statusCode < 500) {
            resolve();
            return;
          }
          retry();
        },
      );
      request.on('error', retry);
      request.on('timeout', () => request.destroy());
    };
    const retry = () => {
      if (Date.now() >= deadline) {
        reject(new Error('The backend did not become ready before the timeout.'));
        return;
      }
      setTimeout(check, 250);
    };
    check();
  });
}

function backendCommand(port) {
  const resourcesBackend = path.join(process.resourcesPath, 'backend', 'ols-backend.exe');
  if (app.isPackaged) {
    return {
      command: resourcesBackend,
      args: ['--host', '127.0.0.1', '--port', String(port)],
    };
  }

  const localBackend = path.join(__dirname, 'build', 'backend', 'ols-backend.exe');
  if (fs.existsSync(localBackend)) {
    return {
      command: localBackend,
      args: ['--host', '127.0.0.1', '--port', String(port)],
    };
  }

  const repoRoot = path.resolve(__dirname, '..');
  const python = process.env.PYTHON || 'python';
  return {
    command: python,
    args: [path.join(repoRoot, 'backend', 'run.py'),
      '--host', '127.0.0.1', '--port', String(port)],
    cwd: path.join(repoRoot, 'backend'),
  };
}

function dataDirectory() {
  return path.join(app.getPath('userData'), 'data');
}

// The backend refuses /api, /ws and /mcp without its access token, which it
// creates in its data directory on first start. Open the window on the
// pairing link so the window's session gets the token as a cookie.
function pairingPath() {
  const tokenFile = path.join(dataDirectory(), 'access_token');
  // MSA_TOKEN, when set in this environment, reaches the backend too and
  // takes precedence over the file there.
  const token = (process.env.MSA_TOKEN || '').trim()
    || fs.readFileSync(tokenFile, 'utf8').trim();
  return `/pair?token=${encodeURIComponent(token)}`;
}

function startBackend(port) {
  const command = backendCommand(port);
  const dataDir = dataDirectory();
  fs.mkdirSync(dataDir, { recursive: true });

  const child = spawn(command.command, command.args, {
    cwd: command.cwd || path.dirname(command.command),
    env: {
      ...process.env,
      MSA_HOST: '127.0.0.1',
      MSA_PORT: String(port),
      MSA_DATA_DIR: dataDir,
    },
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  child.stdout.on('data', (data) => console.log(`[backend] ${data}`.trimEnd()));
  child.stderr.on('data', (data) => console.error(`[backend] ${data}`.trimEnd()));
  backendProcess = child;
  return child;
}

// A looping output must end at the end of its pass: killing the backend under
// it would leave the board looping. Never blocks quitting for long: the
// promise settles on the first of the response ending or failing, the request
// failing or closing, or a hard 6 s timer (a backend that keeps trickling
// its reply never trips the 5 s idle socket timeout).
function stopOutputs() {
  return new Promise((settle) => {
    if (!backendProcess || !backendPort) {
      settle();
      return;
    }
    let timer = null;
    let settled = false;
    const resolve = () => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      settle();
    };
    try {
      timer = setTimeout(resolve, 6_000);
      const token = (process.env.MSA_TOKEN || '').trim()
        || fs.readFileSync(path.join(dataDirectory(), 'access_token'), 'utf8').trim();
      const request = http.request({
        hostname: '127.0.0.1', port: backendPort, path: '/api/mil/safe-stop',
        method: 'POST', timeout: 5_000,
        headers: { Authorization: `Bearer ${token}` },
      }, (response) => {
        response.resume();
        response.on('end', resolve);
        response.on('error', resolve);
        response.on('close', resolve);
      });
      request.on('error', resolve);
      request.on('close', resolve);
      request.on('timeout', () => request.destroy());
      request.end();
    } catch (error) {
      console.warn(`${APP_NAME}: could not stop outputs (${error.message})`);
      resolve();
    }
  });
}

function stopBackend() {
  if (!backendProcess || backendProcess.killed) return;
  if (process.platform === 'win32') {
    // PyInstaller one-file executables have a short-lived parent stub and an
    // extracted worker process. Kill the whole tree or the worker can outlive
    // the Electron window. Wait for taskkill: a child still running when
    // Electron quits is killed with it, before it has reached the worker.
    spawnSync('taskkill', ['/pid', String(backendProcess.pid), '/t', '/f'], {
      windowsHide: true,
      stdio: 'ignore',
      timeout: 10_000,
    });
  } else {
    backendProcess.kill();
  }
  backendProcess = null;
}

async function createMainWindow() {
  const port = await findPort(preferredPort());
  backendPort = port;
  const child = startBackend(port);
  child.once('error', (error) => {
    console.error(`${APP_NAME} backend failed to start`, error);
  });
  child.once('exit', (code, signal) => {
    if (backendProcess === child) backendProcess = null;
    if (!isQuitting && mainWindow && !mainWindow.isDestroyed() && code !== 0) {
      dialog.showErrorBox(APP_NAME, `The backend stopped unexpectedly (${signal || `exit ${code}`}).`);
    }
  });

  try {
    await waitForBackend(port);
  } catch (error) {
    stopBackend();
    throw error;
  }

  mainWindow = new BrowserWindow({
    width: 1440,
    height: 960,
    minWidth: 1024,
    minHeight: 700,
    title: APP_NAME,
    backgroundColor: '#101820',
    webPreferences: {
      contextIsolation: true,
      sandbox: true,
    },
  });
  await mainWindow.loadURL(`http://127.0.0.1:${port}${pairingPath()}`);
  mainWindow.on('closed', () => {
    mainWindow = null;
  });
}

app.whenReady().then(async () => {
  if (!hasSingleInstanceLock) return;
  try {
    await createMainWindow();
  } catch (error) {
    dialog.showErrorBox(APP_NAME, error.message);
    app.quit();
  }
});

let outputsStopped = false;
app.on('before-quit', (event) => {
  isQuitting = true;
  if (outputsStopped) return;
  event.preventDefault();
  stopOutputs().finally(() => {
    outputsStopped = true;
    stopBackend();
    app.quit();
  });
});
app.on('window-all-closed', () => {
  isQuitting = true;
  app.quit();
});
