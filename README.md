# GatiVision

**Can an ordinary lane camera read a registration reliably enough to post a toll or parking fee?** FASTag uses RFID. GatiVision studies a camera-based alternative by measuring exact plate recognition, the share of scans that can proceed automatically, and what happens when a read is ambiguous.

This runnable, local research prototype includes trained neural weights, frame and crop inference, a simulated Indian vehicle registry, a transactional fee ledger, operator review and simulated payment receipts. The operator API runs on loopback. All registrations, challans and tariffs are demonstration fixtures. Vehicle class comes from the registry lookup.

## Run the project

Use Python 3.12 and FFmpeg on PATH (with the camera protocol or capture device enabled). From the repository root:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn gativision.api:app --host 127.0.0.1 --port 8000
```

Open the lane console at **http://127.0.0.1:8000/** and choose **Start capture**. The bundled 11-second synthetic recording contains two approaches. One posts an ₹85 toll and one enters review with a retained plate crop. Open **Account** to see the registered class, dues and challans. Use **Review** to confirm a plate or dismiss an unreadable passage with a note. Refreshing the page leaves capture running.

The console adapts the supplied Figma Make layout and runs directly from FastAPI with local assets. The standby illustration switches to the server’s annotated stream when capture starts. **Manual scan** accepts a plate crop or frame for a toll, parking entry or parking exit. **Settle passage fees** shows the amount for confirmation, records a simulated receipt and refreshes the account. Challans stay on the account.

For individual image requests, open the API explorer at `/docs`. In another terminal, submit the supplied synthetic lane frame, then look up the vehicle:

```bash
curl --fail-with-body -X POST --data-binary @examples/lane.png -H 'Content-Type: image/png' \
  'http://127.0.0.1:8000/scans/3266e207-7795-40eb-97b3-a44bf0767dd4?kind=toll&source=frame'
curl --fail http://127.0.0.1:8000/vehicles/KA01AB1234
```

On a fresh database, the first request recognizes KA01AB1234 and posts an ₹85 car toll. The account shows ₹85 in passage dues and a separate ₹500 simulated challan. Retrying the same request returns the same passage. Use a fresh UUID for each new physical event. The backend assumes the capture client supplies one event per crossing. The video worker generates crossing IDs automatically.

## Connect a live toll camera

Set the input **on the server**, then launch one Uvicorn worker. In the console select **Configured camera / video** and start capture. Supported inputs include a Linux USB capture device, an RTSP camera over TCP, an HTTP(S) MJPEG stream or a local recording. For example:

```bash
GATIVISION_FEED=/dev/video0 GATIVISION_LINE=0.63 python -m uvicorn gativision.api:app
```

For an IP camera, supply its stream URL through the server environment instead of exposing credentials in a browser form. The camera must be reachable from the server. The bundled recording works without camera hardware. A cloud VM needs a reachable network camera or an accessible capture device.

Aim one camera at one approach lane. Keep the plate inside the middle 75% of the preview and position the camera so the vehicle travels **downward across the amber line**. Set `GATIVISION_LINE` to the crossing height divided by frame height, between 0.15 and 0.85. Leave space above the line for consecutive reads. Inspect the green detection box on an approach before relying on readings.

**How video becomes a passage.** FFmpeg decodes to 800×450 at 8 samples per second. A bounded track associates a single plate region by position. It arms upstream of the line and triggers downstream after an 8-pixel margin. Repeated frames and jitter on the line share one crossing. Four missing samples or a large position discontinuity reset the track. Three confident matching reads and a strict majority in the last twelve observations are required for automatic posting. Ambiguity produces a review record. File replays with identical input and calibration use stable IDs. An operator can stop capture or restart after a lost stream. The MJPEG preview is shared by all viewers and the API continues recording while the browser is closed.

**Operating limits.** This is a software lane prototype for a fixed viewpoint. The tracker needs a visible plate-shaped region. Completely missing plates, tailgating, overlapping vehicles and dropped camera frames can cause missed crossings. The system has no independent axle/loop detector, physical barrier control or bank connection. Validate locally with consented traffic footage before making field performance claims.

## Passage workflow

1. Upload a PNG or JPEG up to 2 MB and 2 megapixels. Frame mode searches for one bright horizontal rectangle against a darker background. Crop mode accepts a tight, single-line plate directly.
2. Otsu binarization and vertical projections isolate glyphs. A two-hidden-layer neural classifier predicts each glyph. Format checks, the weakest character score, registry membership and parking session state govern posting.
3. A single SQLite transaction records the event and fee or creates a zero-charge review item. An operator can correct the plate or dismiss the event with a recorded note. Pending evidence is available to the reviewer and removed from the scan record on resolution.
4. Parking entry opens one session per vehicle. Exit charges each started hour, with a one-hour minimum. Timestamps use server receipt time. Toll rates are ₹85/₹220/₹275 and hourly parking rates are ₹20/₹50/₹60 for cars/buses/trucks respectively.
5. A simulated settlement pays the current passage balance and records an idempotent receipt. Challans remain separately visible. A stale amount returns HTTP 409.

The database defaults to `runtime/gativision.db`. Set `GATIVISION_DB` to a new path for a fresh demo. Seed vehicles are KA01AB1234 (car), TS09CD4567 (bus) and MH12EF6789 (truck). This single-site local demo assumes a trusted operator. Public deployment requires authenticated operators, access controls and a retention policy.

## Neural networks experiment

The classifier maps a normalized 18×24 glyph to 128 and 64 ReLU units and a 36-class softmax. Training uses Adam, seed 41, early stopping and 5,400 synthetic glyph samples across four DejaVu fonts, with rotation, resampling and blur. Runtime inference loads NumPy arrays from the included checkpoint. The review threshold of 0.90 applies to the lowest softmax score on the plate. This score is uncalibrated.

The evaluation re-renders the same 100 seeded plate strings at each width and font (600 images). Each table entry is a count out of 100. The classical baseline chooses the nearest clean monospaced glyph template by squared pixel distance. Both methods use the same segmentation.

| Font | Crop width | Template exact | Neural exact | Passed OCR gate | Incorrect among passed |
|---|---:|---:|---:|---:|---:|
| Training-family mono | 120 px | 36 | 60 | 5 | 0 |
| Training-family mono | 240 px | 29 | 100 | 91 | 0 |
| Training-family mono | 360 px | 93 | 97 | 80 | 0 |
| Unseen serif | 120 px | 4 | 17 | 9 | 0 |
| Unseen serif | 240 px | 2 | 35 | 3 | 0 |
| Unseen serif | 360 px | 1 | 25 | 6 | 0 |

Exact match requires every character to match before the review gate. Passing the OCR gate measures coverage before the registry check. The unseen-font result shows why the 240 px mono result cannot be used as a road accuracy claim. The benchmark measures recognition on rendered crops. Field validation needs independently labeled lane captures split by vehicle and site, including night, glare, skew, motion blur and frames with no plate. Measure localization recall, false charges per passage and review workload. Current scope covers single-line state/district/series/number plates; BH, diplomatic and stacked formats need separate handling.

### Reproduce

Install the DejaVu Sans, Sans Mono and Serif TTFs (DejaVu core fonts on Linux) for training and evaluation. Serving the checkpoint requires no fonts.

```bash
python -m pip install -r requirements-train.txt -r requirements-test.txt
OPENBLAS_NUM_THREADS=1 python -m gativision.experiment train
OPENBLAS_NUM_THREADS=1 python -m gativision.experiment evaluate
python -m unittest discover -s tests -v
```

Training rewrites `models/ocr.npz`. Evaluation regenerates the demo images and [benchmark results](models/benchmark.json), including machine-dependent median OCR latency. Tests use isolated temporary databases and cover image-to-fee inference, concurrent retries, parking, review, invalid uploads and settlement.

To exercise the operator interface in Chromium, install the Python Playwright package and Chromium (system executable or Playwright browser), then run `python tests/browser/operator_flow.py`. It starts a temporary API and database, drives recognition, review, account settlement and parking, and checks the mobile layout.

## Portfolio handoff

**Résumé bullet:** Built a live toll-lane console with FFmpeg, neural plate OCR, directional crossing detection and multi-frame voting. Implemented operator review and retry-safe billing, and benchmarked OCR against template matching on 600 synthetic images.

The working console is served at `/`. For a Figma redesign, paste the [operator-console brief](docs/figma-prompt.md) into Figma Make. The API explorer and generated OpenAPI schema describe the running backend.
