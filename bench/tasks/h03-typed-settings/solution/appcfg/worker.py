def pool_size(settings):
    return 1 if settings.debug else settings.workers
