# emsql

An embedded SQL database in pure Baf. A database is one file, or lives in memory. There is no server and no C.

```baf
import (
	"github.com/twharmon/emsql"
	"fmt"
)

type User struct {
	pub id      i64
	@emsql.col("email")
	pub address str
	pub score   *f64 // nil for NULL
}

fn main() error {
	db := try emsql.open("app.emsql") // or ":memory:"
	defer db.close()

	try db.exec("CREATE TABLE IF NOT EXISTS users (id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY, email TEXT NOT NULL UNIQUE, score REAL)")
	try db.write(tx => {
		try tx.exec("INSERT INTO users (email, score) VALUES ($1, $2) ON CONFLICT (email) DO NOTHING", "ada@example.com", 9.5)
		return nil
	})
	return db.read(tx => {
		try for u := range emsql.query<User>(tx, "SELECT * FROM users WHERE id > $1", 0) {
			fmt.println(u.address)
		}
		return nil
	})
}
```

Add it to a project with `baf get github.com/twharmon/emsql`. [example/main.baf](example/main.baf) is a longer example.
emsql needs Baf 0.0.23.

## Using it

| Call | Does |
|---|---|
| `emsql.open(path)`, `emsql.open_with(path, options)` | opens or creates a database |
| `db.read(f)` | runs `f` in a read transaction, which sees one snapshot and never waits |
| `db.write(f)` | runs `f` in the write transaction; commits if it returns `nil`, else rolls back |
| `db.exec(sql, args...)` | runs one statement in a write transaction of its own |
| `tx.exec(sql, args...)` | runs a statement and returns `rows_affected` |
| `tx.exec_script(sql)` | runs statements separated by semicolons |
| `emsql.query<T>(tx, sql, args...)` | returns an `iter.TrySeq<T>`; also `query_one<T>` and `query_all<T>` |
| `tx.query(sql, args...)` | returns rows whose columns are only known at run time |
| `db.migrate(steps)` | brings the schema up to date, see below |
| `db.backup(path)` | writes a copy while others go on reading and writing |
| `db.dump(writer)`, `db.import_sqlite(script)` | writes an SQL script; reads the output of `sqlite3 old.db .dump` |
| `db.integrity_check()`, `db.vacuum()`, `db.checkpoint()`, `db.stats()` | maintenance |

Share one `*DB` between all tasks. Any number of them can read at once. One writes at a time, and the others wait in
line, for 10 seconds at most. A failed statement is undone on its own, and the transaction can go on.

### Migrations

List all steps in the code, and call `migrate` after `open`. It runs the ones that the database does not have yet:

```baf
try db.migrate([]emsql.Migration{
	{name: "users", sql: "CREATE TABLE users (id INTEGER PRIMARY KEY, balance REAL)"},
	{name: "exact balance", sql: "ALTER TABLE users ALTER COLUMN balance TYPE DECIMAL(12, 2) USING CAST(balance AS DECIMAL(12, 2))"},
	{name: "fill names", run: tx => fill_names(tx)},
})
```

Every step is a transaction, so it happens as a whole or not at all. If one fails, those before it stay. Add new steps at the
end only; `migrate` refuses a list that does not fit what the database had. The table `emsql_migrations` says what that was.

### Parameters, results and errors

Parameters are `$1`, `$2`, or `:name` with `emsql.named("name", value)`. `T` is a struct, with columns found by field name
or `@emsql.col`, or a single value. Use a pointer or `emsql.Value` for a column that can be NULL.

`DATE` goes with `time.Date`, `UUID` with `uuid.UUID`, and `DECIMAL` with `emsql.Decimal`, which `emsql.parse_decimal("19.99")`
makes. A `JSON` column fills a field of any type. To store one, pass `try emsql.to_json(value)` or a `json.Value`.

Test errors with `errors.is(err, emsql.err_unique())`, and with `err_constraint`, `err_foreign_key`, `err_check`,
`err_not_null`, `err_type_mismatch`, `err_out_of_range`, `err_timeout`, `err_corrupt`, `err_locked` and others.
`errors.as<*emsql.Error>(err)` gives the table, column and constraint.

## SQL

- **Types:** `INTEGER` (i64), `REAL`, `TEXT` (valid UTF-8), `BLOB`, `BOOLEAN`, `TIMESTAMP` (UTC, in nanoseconds), `DATE`,
  `DECIMAL(p, s)` (exact, up to 18 digits), `UUID`, `JSON`, and `ANY`
- **Tables:** `PRIMARY KEY`, identity columns, `UNIQUE [NULLS NOT DISTINCT]`, `CHECK`, `DEFAULT`, `FOREIGN KEY` with
  `CASCADE`, `RESTRICT` and `SET NULL`, `SET CONSTRAINTS ALL DEFERRED`
- **Schema changes:** `CREATE` and `DROP` of tables and indexes, partial indexes, and `ALTER TABLE` to add, drop and rename
  columns, rename tables, change the type of a column (`TYPE t [USING expression]`), set and drop `NOT NULL` and `DEFAULT`,
  and add and drop `UNIQUE`, `CHECK` and `FOREIGN KEY`. All of them are transactional and check the rows that are there.
- **Queries:** `INNER` and `LEFT JOIN`, `GROUP BY`, `HAVING`, `DISTINCT`, `UNION [ALL]`, `ORDER BY` with `NULLS FIRST/LAST`,
  `LIMIT`, `WITH`, subqueries, `EXPLAIN QUERY PLAN`
- **Changes:** `INSERT` with `ON CONFLICT`, `UPDATE` and `DELETE`, all with `RETURNING`

- **JSON:** `doc->'key'` and `doc->0` give JSON, `->>` gives text; `json_object`, `json_array`, `json_set`, `json_remove`,
  `json_type`, `json_length`, `json_group_array`, `json_group_object`

Not there yet: recursive `WITH`, window functions, `RIGHT` and `FULL JOIN`, views, triggers, full-text search, turning JSON
into rows (`json_each`), indexes on expressions, and changing which columns are the `PRIMARY KEY`.

### Different from SQLite

- Types are strict. `'5'` is not an integer, `1` is not `TRUE`, and a timestamp is written `TIMESTAMP '2024-05-01 10:30:00'`.
- Dates, UUIDs and JSON are types and not text, so they are checked when they are stored. Write them as `DATE '2024-05-01'`,
  `UUID '...'` and `JSON '{"a": 1}'`. JSON is stored in one form, with sorted keys, so equal documents are equal.
- `DECIMAL` is exact: 0.1 + 0.2 is 0.3. Only division, `avg`, `round` and `CAST` round. A number with too many digits for its
  column is an error. `REAL` columns do not mix with it without a `CAST`, but constants such as `19.99` do.
- `ALTER TABLE ... TYPE` refuses to lose anything, such as digits, unless `USING` says how to convert.
- Every table needs a `PRIMARY KEY`, and its columns are never NULL.
- Integer overflow and division by zero are errors.
- Foreign keys are always checked, at the end of each statement. So is uniqueness in an `UPDATE`, and `SET id = id + 1` works.
- `LIKE` is case-sensitive. `ILIKE` is not.
- A scalar subquery that returns two rows is an error.
- `REAL` has no infinity or NaN.

As in SQLite, NULL sorts before everything else.

## The files

The format is emsql's own. SQLite cannot open the files, and emsql cannot open those of SQLite; move data with SQL scripts.
The same goes for files from before format 2 (December 2026): write a script with `.dump` in the shell of the older
version, and run it with this one.

Integers take as many bytes as they need, and the primary key of a row is stored once. A full page moves rows to a
neighbor that has room before it is split. Space from deleted rows is used again, but only `VACUUM` makes the file smaller.

A commit is on the disk when `write` returns. It goes to a log, `app.emsql-wal`, and from there to `app.emsql` at a
checkpoint, which happens every 1000 pages and on closing. Every page and every entry of the log has a CRC-32C, which is
checked when it is read. So is the layout of the page: a damaged file gives `err_corrupt`, and does not stop the program. The next `open` recovers after a crash.

After a large transaction the log is as large as its changes. The next time it starts over, it is cut to twice the size at
which a checkpoint happens.

So a database that is open for writing is two files. Closing it removes the log and leaves one. After a crash the log stays
and may hold commits that `app.emsql` does not have yet, so keep the two together until the next `open`. To copy a database
that is in use, call `db.backup(path)` instead of copying the file.

While the log is above 256 MiB, read transactions older than a minute are ended with `err_timeout`, so that it can start
over. `Options` changes these numbers.

## Limits

- **One process can have a database open for writing**, and then no other process can open it. Several processes can have it
  open with `read_only: true`. Use one `*DB` for all tasks of a process.
- Keep the file on a local disk, because locks do not work on every network file system.
- The changes of a transaction stay in memory until it commits, and `VACUUM` holds a copy of the database. Sorting,
  grouping and hash joins happen in memory as well.
- An index key can have about 1000 bytes with pages of 4 KiB, and more with larger pages.
- There are no statistics about the data, so the planner uses fixed guesses.
- A `WITH` query that is used twice runs twice.

## The shell

```
baf build cmd/emsql -o emsql
./emsql app.emsql                          # interactive
./emsql app.emsql "SELECT * FROM users"    # one statement; also --csv and --json
./emsql app.emsql .schema .check .stats
./emsql app.emsql ".backup copy.emsql"
sqlite3 old.db .dump > old.sql && ./emsql new.emsql ".import-sqlite old.sql"
```

The import picks strict types from the declared types and the values, and lists what it could not take over.

## Speed

emsql against SQLite in three ways: 3.54 called from C, and through `database/sql` in Go with
[mattn/go-sqlite3](https://github.com/mattn/go-sqlite3), which calls SQLite in C, and
[modernc.org/sqlite](https://modernc.org/sqlite), which is SQLite translated to Go. All have a write-ahead log, full
syncs and a cache of 64 MiB, and sort in memory. 200,000 rows on Linux with btrfs and 8 cores (Ryzen 7 7840HS),
Baf 0.0.23, medians of four rounds:

|                                    |   emsql | SQLite, C | Go, mattn | Go, modernc | emsql / SQLite, C | emsql / Go, mattn | emsql / Go, modernc |
| ---------------------------------- | ------: | --------: | --------: | ----------: | ----------------: | ----------------: | ------------------: |
| Insert a row with an index         | 0.78 µs |   0.74 µs |   1.32 µs |     1.80 µs |              1.1x |              0.6x |                0.4x |
| Read a row by primary key          | 0.35 µs |   0.28 µs |   1.46 µs |     1.71 µs |              1.2x |              0.2x |                0.2x |
| Read a row through an index        | 0.47 µs |   0.42 µs |   1.61 µs |     1.98 µs |              1.1x |              0.3x |                0.2x |
| Read a range of 100, per row       | 0.04 µs |   0.03 µs |   0.22 µs |     0.13 µs |              1.1x |              0.2x |                0.3x |
| Scan with LIKE and sum, per row    | 0.03 µs |   0.04 µs |   0.04 µs |     0.07 µs |              0.7x |              0.7x |                0.4x |
| Join by primary key, per row       | 0.12 µs |   0.13 µs |   0.15 µs |     0.29 µs |              1.0x |              0.8x |                0.4x |
| GROUP BY into 1000 groups, per row | 0.04 µs |   0.17 µs |   0.16 µs |     0.27 µs |              0.3x |              0.3x |                0.2x |
| ORDER BY with LIMIT 1, per row     | 0.03 µs |   0.04 µs |   0.04 µs |     0.08 µs |              0.8x |              0.9x |                0.4x |
| ORDER BY of all rows, per row      | 0.14 µs |   0.50 µs |   0.51 µs |     0.88 µs |              0.3x |              0.3x |                0.2x |
| Update a row by primary key        | 0.81 µs |   0.66 µs |   1.14 µs |     1.55 µs |              1.2x |              0.7x |                0.5x |
| Delete every other row, per row    | 0.76 µs |   0.80 µs |   0.84 µs |     1.07 µs |              1.0x |              0.9x |                0.7x |
| Durable commit of one update       |  3.3 ms |    3.3 ms |    3.3 ms |      3.3 ms |              1.0x |              1.0x |                1.0x |
| Size of the file                   |  8.6 MB |    8.2 MB |    8.2 MB |      8.2 MB |              1.0x |              1.0x |                1.0x |
| Weighted average of the times      | 0.34 µs |   0.37 µs |   0.95 µs |     1.18 µs |              0.9x |              0.4x |                0.3x |

The average is a geometric mean, so slow operations do not count for more than fast ones. Reading has 70 % of the weight
and writing 30 %; the weights are in `bench/run.py`.

The most memory that the process had during each part, in MB:

|                                     | emsql | SQLite, C | Go, mattn | Go, modernc |
| ----------------------------------- | ----: | --------: | --------: | ----------: |
| Insert all rows in one transaction  |    19 |        14 |        22 |          32 |
| Read by key, by index, ranges, scan |    25 |        14 |        23 |          33 |
| Join, GROUP BY, ORDER BY            |    41 |        22 |        32 |          47 |
| Update all rows in one transaction  |    41 |        14 |        32 |          37 |
| Read with up to 16 tasks            |    45 |       111 |       127 |         217 |

The large numbers of emsql come from one query, which sorts all rows three times. That takes 8 MB each time, as in SQLite, but
the garbage collector gives memory back late, so the update after it still counts it. In a process of its own, the update
needs 15 MB. Every task shares one cache, while SQLite has one for each connection.

Reads by primary key in a transaction each, in millions per second. SQLite has a connection for each thread:

| Tasks       |    1 |    2 |    4 |    8 |   16 |
| ----------- | ---: | ---: | ---: | ---: | ---: |
| emsql       | 1.74 | 3.17 | 4.68 | 6.95 | 7.75 |
| SQLite, C   | 0.65 | 0.67 | 3.18 | 3.84 | 4.15 |
| Go, mattn   | 0.31 | 0.44 | 0.75 | 0.81 | 0.85 |
| Go, modernc | 0.26 | 0.51 | 0.61 | 0.77 | 0.72 |

With one or two threads, most of the time of SQLite in C goes into locking the file here. emsql locks it only once, when it
opens it.

To run it yourself, with Python 3, gcc, Go and the header files of SQLite:

```
bench/run.py           # a few seconds, shows large differences
bench/run.py --full    # a minute and a half, for numbers to rely on
```

## Tests

`baf test .` runs the ordinary tests, including simulated power loss at every step of a workload, and tasks
that read while another writes and the cache is far too small.

`tests/check.py` looks for mistakes with random tests, for as long as you like. It needs only Python 3:

```
tests/check.py                                  # everything, 10 seconds each
tests/check.py --seconds 600 --seed random      # longer, and different each time
tests/check.py sqlite --seed 411 --count 1      # one of them again
```

| Probe | Checks that |
|---|---|
| `sqlite` | random SQL gives the same results as in SQLite |
| `garbled` | SQL without sense gives errors, and leaves the database sound |
| `alter` | changed tables are sound, and a dump of them makes the same database |
| `decimals`, `documents` | exact numbers and JSON agree with Python |
| `damage` | files with wrong content give errors, even if their checksums are right |
| `faults` | no commit is lost or half there after a power loss or an I/O error |
| `crash` | the same after a process was killed |

Every push runs both, and `baf test` also as an optimized build.
