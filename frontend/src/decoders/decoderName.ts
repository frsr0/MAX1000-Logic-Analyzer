import type { DecoderDescription, DecoderInstance } from '../api/types';

/** Display name: the instance's own name, else its decoder type's name. */
export function decoderName(inst: Pick<DecoderInstance, 'name' | 'decoder_id'>,
                            types: Pick<DecoderDescription, 'id' | 'name'>[]): string {
  return inst.name || types.find((t) => t.id === inst.decoder_id)?.name || inst.decoder_id;
}

/** Decoder instance id -> display name, for labelling waveform rows. */
export function decoderLabelMap(decoders: (Pick<DecoderInstance, 'id' | 'name' | 'decoder_id'>)[],
                                types: Pick<DecoderDescription, 'id' | 'name'>[]): Map<string, string> {
  return new Map(decoders.map((d) => [d.id, decoderName(d, types)]));
}
