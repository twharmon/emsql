//go:build mattn

package main

import (
	"database/sql"

	"github.com/mattn/go-sqlite3"
)

// github.com/mattn/go-sqlite3 calls SQLite in C through cgo.
func open(path string) (*sql.DB, error) {
	sql.Register("bench", &sqlite3.SQLiteDriver{ConnectHook: func(c *sqlite3.SQLiteConn) error {
		_, err := c.Exec("PRAGMA busy_timeout = 10000; PRAGMA journal_mode = WAL; PRAGMA synchronous = FULL; PRAGMA cache_size = -65536; PRAGMA foreign_keys = ON; PRAGMA temp_store = MEMORY", nil)
		return err
	}})
	return sql.Open("bench", "file:"+path)
}
