# Compression sweep results

| rate Hz | codec | elapsed ms | throughput Msps | capture ms | wait ms | readback ms | blocks ms | decode ms | retry ms | session |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1,000,000 | raw | 202 | 0.248 | 90.1 | 1.0 | 33.6 | 33.6 | 0.0 | 0.0 | ses_ded780d770 |
| 1,000,000 | delta_rle | 393 | 0.127 | 83.0 | 1.0 | 27.0 | 23.6 | 3.1 | 0.0 | ses_f36296ad6a |
| 10,000,000 | raw | 449 | 0.111 | 46.0 | 1.1 | 34.5 | 34.5 | 0.0 | 0.0 | ses_d06414654d |
| 10,000,000 | delta_rle | 377 | 0.133 | 40.2 | 1.0 | 28.8 | 24.3 | 4.2 | 0.0 | ses_c0fcb56a5c |

Higher throughput means the hardware returned the capture faster for the same waveform window.