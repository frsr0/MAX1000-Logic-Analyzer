# Compression sweep results

| rate Hz | codec | elapsed ms | throughput Msps | capture ms | wait ms | readback ms | blocks ms | decode ms | retry ms | session |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1,000,000 | raw | 188 | 0.266 | 91.1 | 1.0 | 35.0 | 35.0 | 0.0 | 0.0 | ses_6fd76d75b1 |
| 1,000,000 | delta_rle | 385 | 0.13 | 81.2 | 0.9 | 25.4 | 22.5 | 2.7 | 0.0 | ses_8ca7c64554 |
| 10,000,000 | raw | 380 | 0.132 | 46.7 | 1.2 | 34.7 | 34.7 | 0.0 | 0.0 | ses_a35169543b |
| 10,000,000 | delta_rle | 361 | 0.139 | 35.9 | 1.1 | 24.8 | 22.0 | 2.6 | 0.0 | ses_3c64a9fd71 |

Higher throughput means the hardware returned the capture faster for the same waveform window.