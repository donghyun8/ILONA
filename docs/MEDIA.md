# 이미지 처리 기록

| 선택 | 저장 경로 | 원본 자산 | 처리 |
| --- | --- | --- | --- |
| 1 | `docs/media/monitoring-a.png` | `ppt/media/image80.png` | 원본 바이트 그대로 |
| 2 | `docs/media/monitoring-b.png` | `ppt/media/image81.png` | 원본 바이트 그대로 |
| 3 | `docs/media/assembly.png` | `ppt/media/image129.jpeg` | 얼굴·명찰 두 영역의 개인정보 흐림 처리 |
| 8 | `docs/media/soldering.jpg` | `ppt/media/image128.jpeg` | 원본 바이트 그대로 |

3번은 built-in `image_gen`으로 흐림 처리한 결과에서 얼굴·명찰 부분만 가져와 원본 사진 위에 합쳤습니다. 기기·손·배선·책상 등 나머지 사진은 원본을 사용했습니다. 화면 전체를 다시 생성한 결과는 사용하지 않았습니다.

3번 편집 프롬프트:

> Edit target is this original project assembly photo. Apply a mild privacy blur ONLY to the partially visible face of the person leaning over the table and to the rectangular name badge on the standing person's black shirt in the upper-right quadrant. Preserve every other feature exactly: all hands, wires, circuit boards, owl-shaped physical device on table, tools, laptop, clothing, original composition, colors and 598x337 dimensions. Do not regenerate/reconstruct the scene. Do not add or remove anything. No text, captions, frames or styling. This remains documentary project evidence.

[자료 설명](DEMO.md) · [README](../README.md)
