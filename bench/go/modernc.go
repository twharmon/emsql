//go:build !mattn

package main

import (
	"database/sql"

	_ "modernc.org/sqlite"
)

// modernc.org/sqlite is SQLite translated to Go, so that no C is involved.
func open(path string) (*sql.DB, error) {
	return sql.Open("sqlite", "file:"+path+"?_pragma=busy_timeout(10000)&_pragma=journal_mode(WAL)&_pragma=synchronous(FULL)&_pragma=cache_size(-65536)&_pragma=foreign_keys(ON)&_pragma=temp_store(MEMORY)")
}
