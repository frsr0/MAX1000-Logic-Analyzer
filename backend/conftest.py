import os
import sys
import tempfile
from pathlib import Path

# Isolate test data before any app module reads config
_tmp = tempfile.mkdtemp(prefix="msa_test_")
os.environ.setdefault("MSA_DATA_DIR", _tmp)
# Every /api, /ws and /mcp request needs the access token (app/security.py)
os.environ.setdefault("MSA_TOKEN", "test-token")
# Starlette's test client sends Host: testserver on WebSocket handshakes
os.environ.setdefault("MSA_ALLOWED_HOSTS", "testserver")

sys.path.insert(0, str(Path(__file__).parent))
