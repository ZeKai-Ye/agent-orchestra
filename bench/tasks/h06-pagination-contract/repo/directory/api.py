class Api:
    def __init__(self, table):
        self.table = table
        self.calls = []

    def list_users(self, page, per_page):
        self.calls.append(page)
        items = self.table.query(page * per_page, per_page)
        nxt = page + 1 if len(items) == per_page and (page + 1) * per_page < self.table.count() else None
        return {"items": items, "next": nxt}
