def pool_size(cfg):
    if cfg["debug"] == "1":
        return 1
    return int(cfg["workers"])
