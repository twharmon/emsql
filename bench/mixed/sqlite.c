// Real-world mixed concurrent OLTP benchmark for SQLite in C (see bench/mixed/run.py).
#include <pthread.h>
#include <sqlite3.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static long now_ns(void) {
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec * 1000000000L + t.tv_nsec;
}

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

static uint64_t next_rng(uint64_t *s) {
	uint64_t x = *s;
	x ^= x << 13;
	x ^= x >> 7;
	x ^= x << 17;
	*s = x;
	return x;
}

static void check(sqlite3 *db, int ok) {
	if (!ok) {
		fprintf(stderr, "sqlite: %s\n", sqlite3_errmsg(db));
		exit(1);
	}
}

static void run(sqlite3 *db, const char *sql) {
	int rc;
	do {
		rc = sqlite3_exec(db, sql, NULL, NULL, NULL);
	} while (rc == SQLITE_BUSY);
	check(db, rc == SQLITE_OK);
}

static sqlite3_stmt *prepare(sqlite3 *db, const char *sql) {
	sqlite3_stmt *s;
	check(db, sqlite3_prepare_v3(db, sql, -1, SQLITE_PREPARE_PERSISTENT, &s, NULL) == SQLITE_OK);
	return s;
}

static sqlite3 *connect_db(const char *path, int full_sync) {
	sqlite3 *db;
	int flags = SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_NOMUTEX;
	check(db, sqlite3_open_v2(path, &db, flags, NULL) == SQLITE_OK);
	sqlite3_busy_timeout(db, 10000);
	if (full_sync) {
		run(db, "PRAGMA journal_mode = WAL; PRAGMA synchronous = FULL; PRAGMA cache_size = -65536; PRAGMA foreign_keys = ON; PRAGMA temp_store = MEMORY");
	} else {
		run(db, "PRAGMA journal_mode = WAL; PRAGMA synchronous = NORMAL; PRAGMA cache_size = -65536; PRAGMA foreign_keys = ON; PRAGMA temp_store = MEMORY");
	}
	return db;
}

static void step_done(sqlite3 *db, sqlite3_stmt *s) {
	int rc;
	do {
		rc = sqlite3_step(s);
	} while (rc == SQLITE_BUSY);
	check(db, rc == SQLITE_DONE);
	sqlite3_reset(s);
}

typedef struct {
	const char *path;
	int full_sync;
	long users;
	long posts;
	int id;
	atomic_int *stop;
	atomic_long *ops;
	atomic_long *next_id;
	pthread_barrier_t *ready;
} WorkerArg;

static void *reader_worker(void *p) {
	WorkerArg *a = (WorkerArg *)p;
	sqlite3 *db = connect_db(a->path, a->full_sync);
	sqlite3_stmt *s_pk = prepare(db, "SELECT id, author, views, title FROM posts WHERE id = ?");
	sqlite3_stmt *s_idx = prepare(db, "SELECT id, title, views FROM posts WHERE author = ? LIMIT 10");
	sqlite3_stmt *s_feed = prepare(db, "SELECT p.id, p.title, p.views, u.handle FROM posts p JOIN users u ON u.id = p.author WHERE p.published = 1 AND p.views >= ? ORDER BY p.views DESC LIMIT 20");
	sqlite3_stmt *s_cnt = prepare(db, "SELECT COUNT(*) FROM posts WHERE (published = 1 OR author = ?) AND published = 1");
	// Warm connection cache (emsql shares one cache).
	run(db, "SELECT SUM(views) FROM posts");

	pthread_barrier_wait(a->ready);
	uint64_t rng = 0x9e3779b97f4a7c15ULL + (uint64_t)(a->id + 1) * 1000003ULL;
	long count = 0;
	while (!atomic_load_explicit(a->stop, memory_order_relaxed)) {
		uint64_t op = next_rng(&rng) % 100;
		if (op < 40) {
			long id = (long)(next_rng(&rng) % (uint64_t)a->posts);
			sqlite3_bind_int64(s_pk, 1, id);
			check(db, sqlite3_step(s_pk) == SQLITE_ROW);
			char *t = strdup((const char *)sqlite3_column_text(s_pk, 3));
			check(db, t[0] != 0);
			free(t);
			sqlite3_reset(s_pk);
		} else if (op < 65) {
			long author = (long)(next_rng(&rng) % (uint64_t)a->users);
			sqlite3_bind_int64(s_idx, 1, author);
			long sum = 0;
			int rc;
			while ((rc = sqlite3_step(s_idx)) == SQLITE_ROW) {
				char *t = strdup((const char *)sqlite3_column_text(s_idx, 1));
				sum += sqlite3_column_int64(s_idx, 2) + (t[0] != 0);
				free(t);
			}
			check(db, rc == SQLITE_DONE && sum >= 0);
			sqlite3_reset(s_idx);
		} else if (op < 85) {
			long min_views = (long)(next_rng(&rng) % 45000);
			sqlite3_bind_int64(s_feed, 1, min_views);
			long sum = 0;
			int rc;
			while ((rc = sqlite3_step(s_feed)) == SQLITE_ROW) {
				char *t = strdup((const char *)sqlite3_column_text(s_feed, 1));
				char *h = strdup((const char *)sqlite3_column_text(s_feed, 3));
				sum += sqlite3_column_int64(s_feed, 2) + (t[0] != 0) + (h[0] != 0);
				free(t);
				free(h);
			}
			check(db, rc == SQLITE_DONE && sum >= 0);
			sqlite3_reset(s_feed);
		} else {
			long author = (long)(next_rng(&rng) % (uint64_t)a->users);
			sqlite3_bind_int64(s_cnt, 1, author);
			check(db, sqlite3_step(s_cnt) == SQLITE_ROW);
			check(db, sqlite3_column_int64(s_cnt, 0) >= 0);
			sqlite3_reset(s_cnt);
		}
		count++;
	}
	atomic_fetch_add(a->ops, count);
	sqlite3_finalize(s_pk);
	sqlite3_finalize(s_idx);
	sqlite3_finalize(s_feed);
	sqlite3_finalize(s_cnt);
	sqlite3_close(db);
	return NULL;
}

static void *writer_worker(void *p) {
	WorkerArg *a = (WorkerArg *)p;
	sqlite3 *db = connect_db(a->path, a->full_sync);
	sqlite3_stmt *s_begin = prepare(db, "BEGIN IMMEDIATE");
	sqlite3_stmt *s_commit = prepare(db, "COMMIT");
	sqlite3_stmt *s_u1 = prepare(db, "UPDATE posts SET title = ? WHERE id = ?");
	sqlite3_stmt *s_u2 = prepare(db, "UPDATE posts SET views = views + 1 WHERE id = ?");
	sqlite3_stmt *s_u3 = prepare(db, "UPDATE users SET score = score + 1 WHERE id = ?");
	sqlite3_stmt *s_ins = prepare(db, "INSERT INTO posts (id, author, published, views, title) VALUES (?, ?, 1, ?, ?)");
	sqlite3_stmt *s_del = prepare(db, "DELETE FROM posts WHERE id = ?");

	pthread_barrier_wait(a->ready);
	uint64_t rng = 0x517cc1b727220a95ULL + (uint64_t)(a->id + 1) * 999983ULL;
	long count = 0;
	while (!atomic_load_explicit(a->stop, memory_order_relaxed)) {
		long pid1 = (long)(next_rng(&rng) % (uint64_t)a->posts);
		long pid2 = (long)(next_rng(&rng) % (uint64_t)a->posts);
		long uid = (long)(next_rng(&rng) % (uint64_t)a->users);
		long new_id = atomic_fetch_add(a->next_id, 1) + 1;
		long views = (long)(next_rng(&rng) % 50000);

		step_done(db, s_begin);
		sqlite3_bind_text(s_u1, 1, "updated post title", -1, SQLITE_STATIC);
		sqlite3_bind_int64(s_u1, 2, pid1);
		step_done(db, s_u1);

		sqlite3_bind_int64(s_u2, 1, pid2);
		step_done(db, s_u2);

		sqlite3_bind_int64(s_u3, 1, uid);
		step_done(db, s_u3);

		sqlite3_bind_int64(s_ins, 1, new_id);
		sqlite3_bind_int64(s_ins, 2, uid);
		sqlite3_bind_int64(s_ins, 3, views);
		sqlite3_bind_text(s_ins, 4, "fresh post", -1, SQLITE_STATIC);
		step_done(db, s_ins);

		sqlite3_bind_int64(s_del, 1, new_id);
		step_done(db, s_del);

		step_done(db, s_commit);
		count++;
	}
	atomic_fetch_add(a->ops, count);
	sqlite3_finalize(s_begin);
	sqlite3_finalize(s_commit);
	sqlite3_finalize(s_u1);
	sqlite3_finalize(s_u2);
	sqlite3_finalize(s_u3);
	sqlite3_finalize(s_ins);
	sqlite3_finalize(s_del);
	sqlite3_close(db);
	return NULL;
}

static void *slow_reader_worker(void *p) {
	WorkerArg *a = (WorkerArg *)p;
	sqlite3 *db = connect_db(a->path, a->full_sync);
	sqlite3_stmt *s_begin = prepare(db, "BEGIN");
	sqlite3_stmt *s_sum = prepare(db, "SELECT SUM(views) FROM posts WHERE published = 1");
	sqlite3_stmt *s_end = prepare(db, "COMMIT");
	pthread_barrier_wait(a->ready);
	while (!atomic_load_explicit(a->stop, memory_order_relaxed)) {
		step_done(db, s_begin);
		check(db, sqlite3_step(s_sum) == SQLITE_ROW);
		sqlite3_reset(s_sum);
		usleep(50000);
		step_done(db, s_end);
	}
	sqlite3_finalize(s_begin);
	sqlite3_finalize(s_sum);
	sqlite3_finalize(s_end);
	sqlite3_close(db);
	return NULL;
}

static void seed_db(const char *path, int full_sync, long users, long posts) {
	sqlite3 *db = connect_db(path, full_sync);
	run(db, "CREATE TABLE users (id INTEGER PRIMARY KEY, handle TEXT NOT NULL UNIQUE, score INTEGER NOT NULL)");
	run(db, "CREATE TABLE posts (id INTEGER PRIMARY KEY, author INTEGER NOT NULL REFERENCES users(id), published INTEGER NOT NULL, views INTEGER NOT NULL, title TEXT NOT NULL)");
	run(db, "CREATE INDEX idx_posts_author ON posts (author)");
	run(db, "CREATE INDEX idx_posts_pub_views ON posts (published, views)");

	sqlite3_stmt *su = prepare(db, "INSERT INTO users (id, handle, score) VALUES (?, ?, ?)");
	sqlite3_stmt *sp = prepare(db, "INSERT INTO posts (id, author, published, views, title) VALUES (?, ?, ?, ?, ?)");
	run(db, "BEGIN");
	char buf[64];
	for (long u = 0; u < users; u++) {
		snprintf(buf, sizeof buf, "user_%ld", u);
		sqlite3_bind_int64(su, 1, u);
		sqlite3_bind_text(su, 2, buf, -1, SQLITE_TRANSIENT);
		sqlite3_bind_int64(su, 3, u * 10);
		step_done(db, su);
	}
	for (long p = 0; p < posts; p++) {
		snprintf(buf, sizeof buf, "post title number %ld", p);
		sqlite3_bind_int64(sp, 1, p);
		sqlite3_bind_int64(sp, 2, p * 7919 % users);
		sqlite3_bind_int64(sp, 3, p % 5 != 0 ? 1 : 0);
		sqlite3_bind_int64(sp, 4, p * 104729 % 50000);
		sqlite3_bind_text(sp, 5, buf, -1, SQLITE_TRANSIENT);
		step_done(db, sp);
	}
	run(db, "COMMIT");
	sqlite3_wal_checkpoint_v2(db, NULL, SQLITE_CHECKPOINT_TRUNCATE, NULL, NULL);
	sqlite3_finalize(su);
	sqlite3_finalize(sp);
	sqlite3_close(db);
}

static void run_mixed(const char *path, const char *label, int full_sync, long users, long posts, int readers, int writers, long duration_ms, int with_slow) {
	seed_db(path, full_sync, users, posts);
	char seed_label[64];
	snprintf(seed_label, sizeof seed_label, "%s seed", label);
	report_memory(seed_label);

	atomic_int stop = 0;
	atomic_long read_ops = 0;
	atomic_long write_ops = 0;
	atomic_long next_id = posts + 1000;
	int total = readers + writers + with_slow;
	pthread_barrier_t ready;
	pthread_barrier_init(&ready, NULL, total + 1);

	pthread_t threads[32];
	WorkerArg args[32];
	int t = 0;
	for (int r = 0; r < readers; r++, t++) {
		args[t] = (WorkerArg){path, full_sync, users, posts, r, &stop, &read_ops, &next_id, &ready};
		pthread_create(&threads[t], NULL, reader_worker, &args[t]);
	}
	for (int w = 0; w < writers; w++, t++) {
		args[t] = (WorkerArg){path, full_sync, users, posts, w, &stop, &write_ops, &next_id, &ready};
		pthread_create(&threads[t], NULL, writer_worker, &args[t]);
	}
	if (with_slow) {
		args[t] = (WorkerArg){path, full_sync, users, posts, 0, &stop, &read_ops, &next_id, &ready};
		pthread_create(&threads[t], NULL, slow_reader_worker, &args[t]);
		t++;
	}

	sqlite3 *keep = connect_db(path, full_sync);

	pthread_barrier_wait(&ready);
	long start = now_ns();
	usleep(duration_ms * 1000);
	atomic_store_explicit(&stop, 1, memory_order_relaxed);
	for (int i = 0; i < total; i++) pthread_join(threads[i], NULL);
	long elapsed = now_ns() - start;
	pthread_barrier_destroy(&ready);

	char wal_path[512];
	snprintf(wal_path, sizeof wal_path, "%s-wal", path);
	long wal_pages = 0;
	FILE *wf = fopen(wal_path, "rb");
	if (wf) {
		fseek(wf, 0, SEEK_END);
		long sz = ftell(wf);
		if (sz > 32) wal_pages = (sz - 32) / 4120;
		fclose(wf);
	}
	sqlite3_close(keep);
	printf("%s reads/s\t%ld\n", label, atomic_load(&read_ops) * 1000000000L / elapsed);
	printf("%s writes/s\t%ld\n", label, atomic_load(&write_ops) * 1000000000L / elapsed);
	printf("%s wal_pages\t%ld\n", label, wal_pages);
	report_memory(label);
}

int main(int argc, char **argv) {
	if (argc != 4) return 2;
	const char *dir = argv[1];
	long posts = atol(argv[2]);
	long duration_ms = atol(argv[3]);
	long users = posts / 20;
	if (users < 100) users = 100;

	char p[512];
	snprintf(p, sizeof p, "%s/normal.db", dir);
	run_mixed(p, "normal_6r2w", 0, users, posts, 6, 2, duration_ms, 0);
	snprintf(p, sizeof p, "%s/full.db", dir);
	run_mixed(p, "full_6r2w", 1, users, posts, 6, 2, duration_ms, 0);
	snprintf(p, sizeof p, "%s/writers.db", dir);
	run_mixed(p, "normal_0r8w", 0, users, posts, 0, 8, duration_ms, 0);
	snprintf(p, sizeof p, "%s/writers_full.db", dir);
	run_mixed(p, "full_0r8w", 1, users, posts, 0, 8, duration_ms, 0);
	snprintf(p, sizeof p, "%s/mvcc.db", dir);
	run_mixed(p, "mvcc_4r4w1s", 0, users, posts, 4, 4, duration_ms, 1);
	return 0;
}
