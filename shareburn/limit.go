package main

import (
	"net"
	"net/http"
	"net/netip"
	"strings"
	"sync"
	"time"
)

const maxTrackedKeys = 100_000

// limiter counts events per key in fixed windows. It lives in memory only, so
// client addresses are never written to disk and a restart resets the counts.
type limiter struct {
	max    int // 0 means unlimited.
	window time.Duration
	now    func() time.Time

	mu     sync.Mutex
	start  time.Time
	counts map[string]int
}

func newLimiter(max int, window time.Duration, now func() time.Time) *limiter {
	return &limiter{max: max, window: window, now: now, counts: map[string]int{}}
}

// allow records an event and returns zero, or returns how long to wait.
func (l *limiter) allow(key string) time.Duration {
	if l.max == 0 {
		return 0
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	now := l.now()
	if now.Sub(l.start) >= l.window {
		l.start = now
		l.counts = map[string]int{}
	}
	count, known := l.counts[key]
	if count >= l.max {
		return l.start.Add(l.window).Sub(now)
	}
	if !known && len(l.counts) >= maxTrackedKeys {
		for other := range l.counts { // Forget an arbitrary key to bound memory.
			delete(l.counts, other)
			break
		}
	}
	l.counts[key]++
	return 0
}

// clientKey identifies a client by IPv4 address or IPv6 /64 network.
func clientKey(r *http.Request, trustProxy bool) string {
	host, _, err := net.SplitHostPort(r.RemoteAddr)
	if err != nil {
		host = r.RemoteAddr
	}
	if trustProxy {
		// Only the last entry was written by our own proxy.
		if all := r.Header.Values("X-Forwarded-For"); len(all) > 0 {
			list := strings.Split(all[len(all)-1], ",")
			host = strings.TrimSpace(list[len(list)-1])
		}
	}
	address, err := netip.ParseAddr(host)
	if err != nil {
		return "unknown"
	}
	address = address.Unmap().WithZone("")
	if address.Is6() {
		network, _ := address.Prefix(64)
		return network.String()
	}
	return address.String()
}
