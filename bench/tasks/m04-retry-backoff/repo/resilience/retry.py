import time


def retry(fn, attempts=3, base=0.1, sleep=time.sleep):
    for _ in range(attempts):
        try:
            return fn()
        except Exception:
            sleep(base)
    raise RuntimeError("all attempts failed")
