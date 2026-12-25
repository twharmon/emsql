"""Opens files with wrong content under right checksums, as a stranger could make them.

Reading and writing them may fail, but must not crash or go on without end.
"""
import os, random, struct, subprocess

from . import Problem, Slow, drive, remove

PAGE = 4096
INTERIOR = 3

SETUP = [
    "CREATE TABLE a (id INTEGER PRIMARY KEY, n INTEGER, s TEXT, d DECIMAL(8, 2) DEFAULT 1.5, j JSON, u UUID DEFAULT uuid())",
    "CREATE INDEX an ON a (n)",
    "CREATE UNIQUE INDEX s1 ON a (s, id)",
    "CREATE TABLE b (id INTEGER PRIMARY KEY, a INTEGER REFERENCES a, t TEXT)",
    *(f"INSERT INTO a (id, n, s, j) VALUES ({i}, {i * 7 % 101}, 'v{i}', JSON '[{i}, {{\"k\": \"x\"}}]')" for i in range(3000)),
    *(f"INSERT INTO b VALUES ({i}, {i * 3 % 2500}, '{'long' * (i * 17 % 3000)}')" for i in range(60)),
    "DELETE FROM a WHERE id > 2500",
]
USE = [
    "SELECT count(*) FROM a",
    "SELECT * FROM a ORDER BY n",
    "SELECT * FROM a WHERE n > 5 AND n < 50",
    "SELECT * FROM a WHERE s = 'v7'",
    "SELECT s FROM a ORDER BY s DESC",
    "SELECT length(t) FROM b",
    "SELECT a.id FROM a JOIN b ON b.a = a.id",
    "CHECK",
    "UPDATE a SET n = n + 1 WHERE id % 3 = 0",
    "INSERT INTO a (id, n, s) SELECT id + 100000, n, s FROM a",
    "DELETE FROM a WHERE id % 2 = 0",
    "ALTER TABLE a ALTER COLUMN n TYPE REAL",
    "DROP TABLE b",
    "VACUUM",
    "CHECK",
]

CRC = []
for i in range(256):
    for _ in range(8):
        i = i >> 1 ^ (0x82F63B78 if i & 1 else 0)
    CRC.append(i)


def crc32c(data):
    c = 0xFFFFFFFF
    for x in data:
        c = CRC[(c ^ x) & 255] ^ c >> 8
    return c ^ 0xFFFFFFFF


def good_file(tools):
    path = tools.path("damage.db")
    if not os.path.exists(path):
        # Other processes may be doing the same.
        own = tools.path(f"damage{os.getpid()}.db")
        remove(own)
        for answer in drive(tools, SETUP, own):
            if "error" in answer:
                raise Problem(answer["error"])
        os.replace(own, path)
    with open(path, "rb") as f:
        return bytearray(f.read())


def damage(r, b):
    pages = len(b) // PAGE

    def seal(at):
        b[at:at + 4] = struct.pack("<I", crc32c(b[at + 4:at + PAGE]))

    if r.random() < 0.3:
        # The content of another page.
        to, source = r.randrange(1, pages) * PAGE, r.randrange(1, pages) * PAGE
        b[to + 8:to + PAGE] = b[source + 8:source + PAGE]
        seal(to)
    if r.random() < 0.3:
        # Another child, which can make a loop.
        at = r.choice([p * PAGE for p in range(pages) if b[p * PAGE + 8] == INTERIOR])
        cells = struct.unpack_from("<H", b, at + 10)[0]
        i = r.randrange(cells + 1)
        child = at + 16 if i == cells else at + struct.unpack_from("<H", b, at + 24 + i * 2)[0]
        if child + 4 <= at + PAGE:
            b[child:child + 4] = struct.pack("<I", r.randrange(pages + 2))
        seal(at)
    for _ in range(r.choice([1, 1, 2, 4])):
        at = r.randrange(pages) * PAGE
        # Half of the time near the start, where the header and the positions of cells are.
        i = at + 4 + r.randrange(60 if r.random() < 0.5 else PAGE - 4)
        b[i] = r.choice([0, 1, 127, 128, 255, r.randrange(256), b[i] ^ 1 << r.randrange(8)])
        seal(at)


def run(seed, tools):
    r = random.Random(seed)
    b = good_file(tools)
    damage(r, b)
    path = tools.path(f"damaged{seed}.db")
    with open(path, "wb") as f:
        f.write(b)
    try:
        done = subprocess.run([tools.driver, path], input="\n".join(USE) + "\n", capture_output=True, text=True, errors="replace", timeout=30)
    except subprocess.TimeoutExpired:
        raise Problem("no end after 30 seconds")
    finally:
        remove(path)
    # Refusing to open the file is fine.
    if done.returncode not in (0, 1) or "panic" in done.stderr or done.returncode and "emsql: " not in done.stderr:
        raise Problem(f"code {done.returncode}: {done.stderr[:1500]}")
    return 1
