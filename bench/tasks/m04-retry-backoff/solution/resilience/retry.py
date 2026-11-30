import time


def delays(attempts, base, factor=2.0, max_delay=None):
    out = []
    for i in range(max(0, attempts - 1)):
        value = base * factor ** i
        if max_delay is not None:
            value = min(value, max_delay)
        out.append(value)
    return out


def retry(fn, attempts=3, base=0.1, factor=2.0, max_delay=None, retry_on=(Exception,), sleep=time.sleep):
    if attempts < 1:
        raise ValueError("attempts must be >= 1")
    waits = delays(attempts, base, factor, max_delay)
    for index in range(attempts):
        try:
            return fn()
        except retry_on:
            if index == attempts - 1:
                raise
            sleep(waits[index])
