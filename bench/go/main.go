// The Go part of the benchmark, see run.py. It is built once for each driver:
// see modernc.go and mattn.go. main.baf and sqlite.c do the same work.
package main

import (
	"context"
	"database/sql"
	"fmt"
	"log"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"
)

var (
	ctx  = context.Background()
	rows int
)

func check(err error) {
	if err != nil {
		log.Fatal(err)
	}
}

func report(name string, count int, start time.Time) {
	fmt.Printf("%s\t%d\n", name, time.Since(start).Nanoseconds()/int64(count))
}

// Prints the most memory that was in use since the last call, and starts over.
func reportMemory(name string) {
	status, err := os.ReadFile("/proc/self/status")
	check(err)
	for line := range strings.Lines(string(status)) {
		var kb int
		if n, _ := fmt.Sscanf(line, "VmHWM: %d", &kb); n == 1 {
			fmt.Printf("memory %s\t%d\n", name, kb*1024)
		}
	}
	check(os.WriteFile("/proc/self/clear_refs", []byte("5"), 0))
}

func spread(i int) int { return i * 7919 % rows }

func run(c *sql.Conn, query string) {
	_, err := c.ExecContext(ctx, query)
	check(err)
}

func prepare(c *sql.Conn, query string) *sql.Stmt {
	s, err := c.PrepareContext(ctx, query)
	check(err)
	return s
}

func readOne(s *sql.Stmt, id int) {
	var name string
	check(s.QueryRow(id).Scan(&name))
}

func number(c *sql.Conn, query string, times int) {
	s := prepare(c, query)
	defer s.Close()
	for range times {
		var n int64
		check(s.QueryRow().Scan(&n))
	}
}

func main() {
	var err error
	rows, err = strconv.Atoi(os.Args[2])
	check(err)
	db, err := open(os.Args[1])
	check(err)
	defer db.Close()
	c, err := db.Conn(ctx)
	check(err)
	defer c.Close()
	run(c, "CREATE TABLE t (id INTEGER PRIMARY KEY, k INTEGER NOT NULL, name TEXT NOT NULL); CREATE INDEX tk ON t (k)")

	s := prepare(c, "INSERT INTO t VALUES (?, ?, ?)")
	start := time.Now()
	run(c, "BEGIN")
	for i := range rows {
		_, err := s.Exec(i, spread(i), "name of the row")
		check(err)
	}
	run(c, "COMMIT")
	report("insert", rows, start)
	reportMemory("insert")
	s.Close()

	s = prepare(c, "SELECT name FROM t WHERE id = ?")
	start = time.Now()
	run(c, "BEGIN")
	for i := range rows {
		readOne(s, spread(i))
	}
	run(c, "COMMIT")
	report("read by key", rows, start)
	s.Close()

	s = prepare(c, "SELECT name FROM t WHERE k = ?")
	start = time.Now()
	run(c, "BEGIN")
	for i := range rows {
		readOne(s, spread(i))
	}
	run(c, "COMMIT")
	report("read by index", rows, start)
	s.Close()

	s = prepare(c, "SELECT k FROM t WHERE id >= ? ORDER BY id LIMIT 100")
	start = time.Now()
	run(c, "BEGIN")
	for i := range rows / 40 {
		r, err := s.Query(spread(i))
		check(err)
		sum := 0
		for r.Next() {
			var k int
			check(r.Scan(&k))
			sum += k
		}
		check(r.Err())
		r.Close()
		if sum < 0 {
			log.Fatal("wrong sum")
		}
	}
	run(c, "COMMIT")
	report("range", rows/40*100, start)
	s.Close()

	start = time.Now()
	number(c, "SELECT sum(k) FROM t WHERE name LIKE 'n%'", 5)
	report("scan", 5*rows, start)
	reportMemory("read")
	start = time.Now()
	number(c, "SELECT count(*) FROM t a JOIN t b ON b.id = a.k WHERE a.id % 2 = 0", 3)
	report("join", 3*rows/2, start)
	start = time.Now()
	number(c, "SELECT count(*) FROM (SELECT k % 1000 AS g, sum(id) AS s FROM t GROUP BY k % 1000) q", 3)
	report("group", 3*rows, start)
	start = time.Now()
	number(c, "SELECT id FROM t ORDER BY name, k DESC LIMIT 1", 3)
	report("sort", 3*rows, start)
	start = time.Now()
	number(c, fmt.Sprintf("SELECT id FROM t ORDER BY name, k LIMIT 1 OFFSET %d", rows-1), 3)
	report("sort all", 3*rows, start)
	reportMemory("query")

	s = prepare(c, "UPDATE t SET name = ? WHERE id = ?")
	start = time.Now()
	run(c, "BEGIN")
	for i := range rows {
		_, err := s.Exec("another name", spread(i))
		check(err)
	}
	run(c, "COMMIT")
	report("update", rows, start)
	s.Close()

	s = prepare(c, "UPDATE t SET k = k + 1 WHERE id = ?")
	start = time.Now()
	for i := range rows / 1000 {
		_, err := s.Exec(spread(i))
		check(err)
	}
	report("commit", rows/1000, start)
	reportMemory("update")
	s.Close()

	for _, tasks := range []int{1, 2, 4, 8, 16} {
		var ready, done sync.WaitGroup
		begin := make(chan struct{})
		for w := range tasks {
			ready.Add(1)
			done.Add(1)
			go func() {
				c, err := db.Conn(ctx)
				check(err)
				s := prepare(c, "SELECT name FROM t WHERE id = ?")
				// Fills the cache of this connection.
				number(c, "SELECT sum(length(name)) FROM t", 1)
				ready.Done()
				<-begin
				for i := range rows / 2 {
					readOne(s, spread(i+w*1000))
				}
				done.Done()
				s.Close()
				c.Close()
			}()
		}
		ready.Wait()
		start = time.Now()
		close(begin)
		done.Wait()
		fmt.Printf("parallel %d\t%d\n", tasks, int64(tasks*(rows/2))*1e9/time.Since(start).Nanoseconds())
	}
	reportMemory("parallel")

	start = time.Now()
	run(c, "BEGIN; DELETE FROM t WHERE id % 2 = 0; COMMIT")
	report("delete", rows/2, start)
}
