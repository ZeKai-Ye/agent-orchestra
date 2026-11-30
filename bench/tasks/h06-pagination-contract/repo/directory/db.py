class Table:
    def __init__(self, rows):
        self.rows = list(rows)
        self.queries = 0

    def query(self, offset, limit):
        self.queries += 1
        return self.rows[offset:offset + limit]

    def count(self):
        return len(self.rows)
