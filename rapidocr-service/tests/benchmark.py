"""Measure a running service. Standard library only.

    OCR_API_KEY=... python3 tests/benchmark.py [URL] [IMAGE]
"""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import statistics
import sys
import time
from urllib.request import Request, urlopen

url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8001"
path = sys.argv[2] if len(sys.argv) > 2 else Path(__file__).parent / "data/ch_en_num.jpg"
image = Path(path).read_bytes()
body = b'--x\r\nContent-Disposition: form-data; name="image"; filename="x"\r\n\r\n' + image + b"\r\n--x--\r\n"
headers = {
    "Authorization": f"Bearer {os.environ['OCR_API_KEY']}",
    "Content-Type": "multipart/form-data; boundary=x",
}


def once(_=None) -> float:
    started = time.perf_counter()
    with urlopen(Request(f"{url}/v1/ocr", body, headers), timeout=300) as response:
        json.load(response)
    return (time.perf_counter() - started) * 1000


with urlopen(f"{url}/health") as response:
    health = json.load(response)
print(f"{health['model']} on {health['provider']}")
print(f"first request  {once():7.0f} ms")
times = []
deadline = time.monotonic() + 20
while len(times) < 5 or (len(times) < 50 and time.monotonic() < deadline):
    times.append(once())
print(f"median of {len(times):<4} {statistics.median(times):7.0f} ms")
print(f"slowest        {max(times):7.0f} ms")
started = time.perf_counter()
with ThreadPoolExecutor(4) as pool:
    list(pool.map(once, range(8)))
print(f"4 clients      {8 / (time.perf_counter() - started):7.2f} images/s")
