class Api:
    def __init__(self, table):
        self.table = table
        self.calls = []

    def list_users(self, page, per_page):
        if page < 1 or per_page < 1:
            raise ValueError("page and per_page are 1-based and must be >= 1")
        self.calls.append(page)
        offset = (page - 1) * per_page
        items = self.table.query(offset, per_page)
        nxt = page + 1 if offset + len(items) < self.table.count() else None
        return {"items": items, "next": nxt}
