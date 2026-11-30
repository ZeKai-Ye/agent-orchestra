def split(total_cents, parts):
    share = total_cents / parts
    return [int(share)] * parts
