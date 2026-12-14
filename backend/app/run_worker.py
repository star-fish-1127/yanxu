import logging
import time

from app.worker import run_once

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

while True:
    try:
        claimed = run_once()
        if not claimed:
            time.sleep(0.25)
    except Exception:
        logging.exception("Worker iteration failed")
        time.sleep(1)
