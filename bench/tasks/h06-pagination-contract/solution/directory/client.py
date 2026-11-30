def iter_all(api, per_page):
    page = 1
    while page is not None:
        result = api.list_users(page, per_page)
        yield from result["items"]
        page = result["next"]
