// The SQLite half of the benchmark, see run.py. main.baf and go/main.go do the same work.
#include <pthread.h>
#include <sqlite3.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static const char *path;
static long rows;

static long now(void) {
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec * 1000000000L + t.tv_nsec;
}

static void report(const char *name, long count, long start) {
	printf("%s\t%ld\n", name, (now() - start) / count);
}

// Prints the most memory that was in use since the last call, and starts over.
static void report_memory(const char *name) {
	char line[200];
	long kb = 0;
	FILE *f = fopen("/proc/self/status", "r");
	while (f && fgets(line, sizeof line, f)) sscanf(line, "VmHWM: %ld", &kb);
	if (f) fclose(f);
	printf("memory %s\t%ld\n", name, kb * 1024);
	f = fopen("/proc/self/clear_refs", "w");
	if (f) {
		fputs("5", f);
		fclose(f);
	}
}

static long spread(long i) { return i * 7919 % rows; }

static void check(sqlite3 *db, int is_ok) {
	if (!is_ok) {
		fprintf(stderr, "sqlite: %s\n", sqlite3_errmsg(db));
		exit(1);
	}
}

static void run(sqlite3 *db, const char *sql) {
	check(db, sqlite3_exec(db, sql, NULL, NULL, NULL) == SQLITE_OK);
}

static sqlite3_stmt *prepare(sqlite3 *db, const char *sql) {
	sqlite3_stmt *s;
	check(db, sqlite3_prepare_v3(db, sql, -1, SQLITE_PREPARE_PERSISTENT, &s, NULL) == SQLITE_OK);
	return s;
}

// One connection for each thread, so none of them needs SQLite's mutexes.
static sqlite3 *connect(void) {
	sqlite3 *db;
	int flags = SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_NOMUTEX;
	check(db, sqlite3_open_v2(path, &db, flags, NULL) == SQLITE_OK);
	sqlite3_busy_timeout(db, 10000);
	run(db, "PRAGMA journal_mode = WAL; PRAGMA synchronous = FULL; PRAGMA cache_size = -65536; PRAGMA foreign_keys = ON; PRAGMA temp_store = MEMORY");
	return db;
}

// Runs a statement that returns no rows.
static void change(sqlite3 *db, sqlite3_stmt *s) {
	check(db, sqlite3_step(s) == SQLITE_DONE);
	sqlite3_reset(s);
}

// Reads one text and copies it, since the caller of a library would keep it.
static void read_one(sqlite3 *db, sqlite3_stmt *s, long id) {
	sqlite3_bind_int64(s, 1, id);
	check(db, sqlite3_step(s) == SQLITE_ROW);
	char *copy = strdup((const char *)sqlite3_column_text(s, 0));
	check(db, copy[0] != 0);
	free(copy);
	sqlite3_reset(s);
}

static void number(sqlite3 *db, const char *sql, int times) {
	sqlite3_stmt *s = prepare(db, sql);
	for (int i = 0; i < times; i++) {
		check(db, sqlite3_step(s) == SQLITE_ROW);
		sqlite3_reset(s);
	}
	sqlite3_finalize(s);
}

static pthread_barrier_t ready;

static void *reader(void *arg) {
	long w = (long)arg;
	sqlite3 *db = connect();
	sqlite3_stmt *s = prepare(db, "SELECT name FROM t WHERE id = ?");
	// Fills the cache of this connection. emsql's tasks share one, which is full by now.
	number(db, "SELECT sum(length(name)) FROM t", 1);
	pthread_barrier_wait(&ready);
	for (long i = 0; i < rows / 2; i++) {
		read_one(db, s, spread(i + w * 1000));
	}
	pthread_barrier_wait(&ready);
	sqlite3_finalize(s);
	sqlite3_close(db);
	return NULL;
}

int main(int argc, char **argv) {
	if (argc != 3) return 2;
	path = argv[1];
	rows = atol(argv[2]);
	sqlite3 *db = connect();
	run(db, "CREATE TABLE t (id INTEGER PRIMARY KEY, k INTEGER NOT NULL, name TEXT NOT NULL); CREATE INDEX tk ON t (k)");

	sqlite3_stmt *s = prepare(db, "INSERT INTO t VALUES (?, ?, ?)");
	long start = now();
	run(db, "BEGIN");
	for (long i = 0; i < rows; i++) {
		sqlite3_bind_int64(s, 1, i);
		sqlite3_bind_int64(s, 2, spread(i));
		sqlite3_bind_text(s, 3, "name of the row", -1, SQLITE_STATIC);
		change(db, s);
	}
	run(db, "COMMIT");
	report("insert", rows, start);
	report_memory("insert");
	sqlite3_finalize(s);

	s = prepare(db, "SELECT name FROM t WHERE id = ?");
	start = now();
	run(db, "BEGIN");
	for (long i = 0; i < rows; i++) read_one(db, s, spread(i));
	run(db, "COMMIT");
	report("read by key", rows, start);
	sqlite3_finalize(s);

	s = prepare(db, "SELECT name FROM t WHERE k = ?");
	start = now();
	run(db, "BEGIN");
	for (long i = 0; i < rows; i++) read_one(db, s, spread(i));
	run(db, "COMMIT");
	report("read by index", rows, start);
	sqlite3_finalize(s);

	s = prepare(db, "SELECT k FROM t WHERE id >= ? ORDER BY id LIMIT 100");
	start = now();
	run(db, "BEGIN");
	for (long i = 0; i < rows / 40; i++) {
		long sum = 0;
		sqlite3_bind_int64(s, 1, spread(i));
		while (sqlite3_step(s) == SQLITE_ROW) sum += sqlite3_column_int64(s, 0);
		check(db, sum >= 0);
		sqlite3_reset(s);
	}
	run(db, "COMMIT");
	report("range", rows / 40 * 100, start);
	sqlite3_finalize(s);

	start = now();
	number(db, "SELECT sum(k) FROM t WHERE name LIKE 'n%'", 5);
	report("scan", 5 * rows, start);
	report_memory("read");
	start = now();
	number(db, "SELECT count(*) FROM t a JOIN t b ON b.id = a.k WHERE a.id % 2 = 0", 3);
	report("join", 3 * rows / 2, start);
	start = now();
	number(db, "SELECT count(*) FROM (SELECT k % 1000 AS g, sum(id) AS s FROM t GROUP BY k % 1000) q", 3);
	report("group", 3 * rows, start);
	start = now();
	number(db, "SELECT id FROM t ORDER BY name, k DESC LIMIT 1", 3);
	report("sort", 3 * rows, start);
	char all[100];
	snprintf(all, sizeof all, "SELECT id FROM t ORDER BY name, k LIMIT 1 OFFSET %ld", rows - 1);
	start = now();
	number(db, all, 3);
	report("sort all", 3 * rows, start);
	report_memory("query");

	s = prepare(db, "UPDATE t SET name = ? WHERE id = ?");
	start = now();
	run(db, "BEGIN");
	for (long i = 0; i < rows; i++) {
		sqlite3_bind_text(s, 1, "another name", -1, SQLITE_STATIC);
		sqlite3_bind_int64(s, 2, spread(i));
		change(db, s);
	}
	run(db, "COMMIT");
	report("update", rows, start);
	sqlite3_finalize(s);

	s = prepare(db, "UPDATE t SET k = k + 1 WHERE id = ?");
	start = now();
	for (long i = 0; i < rows / 1000; i++) {
		sqlite3_bind_int64(s, 1, spread(i));
		change(db, s);
	}
	report("commit", rows / 1000, start);
	report_memory("update");
	sqlite3_finalize(s);

	for (long tasks = 1; tasks <= 16; tasks *= 2) {
		pthread_t threads[16];
		pthread_barrier_init(&ready, NULL, tasks + 1);
		for (long w = 0; w < tasks; w++) pthread_create(&threads[w], NULL, reader, (void *)w);
		pthread_barrier_wait(&ready);
		start = now();
		pthread_barrier_wait(&ready);
		printf("parallel %ld\t%ld\n", tasks, tasks * (rows / 2) * 1000000000L / (now() - start));
		for (long w = 0; w < tasks; w++) pthread_join(threads[w], NULL);
		pthread_barrier_destroy(&ready);
	}
	report_memory("parallel");

	start = now();
	run(db, "BEGIN; DELETE FROM t WHERE id % 2 = 0; COMMIT");
	report("delete", rows / 2, start);
	sqlite3_close(db);
	return 0;
}
