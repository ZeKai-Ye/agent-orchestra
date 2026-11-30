def iter_all(api, per_page):
    page = 1
    while True:
        result = api.list_users(page, per_page)
        yield from result["items"]
        if result["next"] is None or len(result["items"]) == per_page:
            return
        page = result["next"]
