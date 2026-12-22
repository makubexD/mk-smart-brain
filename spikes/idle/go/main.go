package main

import (
	"context"
	"log"
	"net/http"
	"os"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/teambition/rrule-go"
)

// Referenced so the linker keeps them: the Python service imports the equivalents.
var (
	_ = mcp.NewServer(&mcp.Implementation{Name: "spike", Version: "0"}, nil)
	_ = must(rrule.StrToRRule("FREQ=DAILY;COUNT=1"))
)

func must[T any](value T, err error) T {
	if err != nil {
		log.Fatal(err)
	}
	return value
}

func main() {
	pool := must(pgxpool.New(context.Background(), os.Getenv("DATABASE_URL")))
	http.HandleFunc("GET /health", func(w http.ResponseWriter, r *http.Request) {
		if _, err := pool.Exec(r.Context(), "SELECT 1"); err != nil {
			http.Error(w, err.Error(), http.StatusServiceUnavailable)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		w.Write([]byte(`{"ok":true}`))
	})
	log.Fatal(http.ListenAndServe(":8000", nil))
}
