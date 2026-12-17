import { expect, it } from 'vitest';
import { decoderLabelMap, decoderName } from './decoderName';

const types = [{ id: 'uart', name: 'UART' }];

it('names a decoder by its own name, else its type, else its id', () => {
  expect(decoderName({ name: 'MIL link', decoder_id: 'uart' }, types)).toBe('MIL link');
  expect(decoderName({ name: '', decoder_id: 'uart' }, types)).toBe('UART');
  expect(decoderName({ name: '', decoder_id: 'mystery' }, types)).toBe('mystery');
});

it('maps decoder ids to their names', () => {
  expect([...decoderLabelMap([
    { id: 'a', name: 'MIL link', decoder_id: 'uart' }, { id: 'b', name: '', decoder_id: 'uart' }], types)])
    .toEqual([['a', 'MIL link'], ['b', 'UART']]);
  expect(decoderLabelMap([], types).size).toBe(0);
});
