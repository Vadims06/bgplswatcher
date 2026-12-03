package main

import (
	"context"
	"reflect"
	"slices"
	"testing"

	api "github.com/osrg/gobgp/v4/api"
	"github.com/osrg/gobgp/v4/pkg/apiutil"
	"github.com/osrg/gobgp/v4/pkg/server"
)

func TestPeerTimersRetryConnectionQuickly(t *testing.T) {
	s := server.NewBgpServer()
	go s.Serve()
	defer s.Stop()
	if err := s.StartBgp(context.Background(), &api.StartBgpRequest{
		Global: &api.Global{Asn: 65000, RouterId: "192.0.2.1", ListenPort: -1},
	}); err != nil {
		t.Fatal(err)
	}
	err := s.AddPeer(context.Background(), &api.AddPeerRequest{Peer: &api.Peer{
		Conf:   &api.PeerConf{NeighborAddress: "192.0.2.2", PeerAsn: 65000},
		Timers: newPeerTimers(),
	}})
	if err != nil {
		t.Fatal(err)
	}
	var got *api.Timers
	err = s.ListPeer(context.Background(), &api.ListPeerRequest{}, func(peer *api.Peer) { got = peer.Timers })
	if err != nil {
		t.Fatal(err)
	}
	if got.Config.ConnectRetry != 10 {
		t.Errorf("ConnectRetry = %d, want 10", got.Config.ConnectRetry)
	}
	if got.Config.HoldTime != 90 {
		t.Errorf("HoldTime = %d, want 90 (GoBGP default)", got.Config.HoldTime)
	}
}

func withdrawal(id uint32) *apiutil.Path { return &apiutil.Path{Withdrawal: true, PeerASN: id} }
func announcement(id uint32) *apiutil.Path {
	return &apiutil.Path{PeerASN: id}
}

func sweptIDs(paths []*apiutil.Path) []uint32 {
	ids := []uint32{}
	for _, path := range paths {
		ids = append(ids, path.PeerASN)
	}
	slices.Sort(ids)
	return ids
}

func mustBe(t *testing.T, want any, got any) {
	t.Helper()
	if !reflect.DeepEqual(want, got) {
		t.Fatalf("got %v, want %v", got, want)
	}
}

const testPeer = "192.0.2.2"
const testEndpoint = "127.0.0.1:50051"

func TestStaleTracker(t *testing.T) {
	tests := []struct {
		name string
		run  func(t *testing.T, tracker *staleTracker) []uint32
		want []uint32
	}{
		{"unchanged topology after reset withdraws nothing", func(t *testing.T, tracker *staleTracker) []uint32 {
			tracker.PeerDown(testPeer)
			mustBe(t, false, tracker.Path(testPeer, testEndpoint, "node-a", withdrawal(1)))
			mustBe(t, false, tracker.Path(testPeer, testEndpoint, "node-b", withdrawal(2)))
			tracker.PeerUp(testPeer)
			mustBe(t, true, tracker.Path(testPeer, testEndpoint, "node-a", announcement(1)))
			mustBe(t, true, tracker.Path(testPeer, testEndpoint, "node-b", announcement(2)))
			return sweptIDs(tracker.Sweep(testPeer, 0))
		}, []uint32{}},
		{"node missing after reset is withdrawn at End-of-RIB", func(t *testing.T, tracker *staleTracker) []uint32 {
			tracker.PeerDown(testPeer)
			tracker.Path(testPeer, testEndpoint, "node-a", withdrawal(1))
			tracker.Path(testPeer, testEndpoint, "node-b", withdrawal(2))
			tracker.Path(testPeer, testEndpoint, "node-c", withdrawal(3))
			tracker.PeerUp(testPeer)
			tracker.Path(testPeer, testEndpoint, "node-b", announcement(2))
			return sweptIDs(tracker.Sweep(testPeer, 0))
		}, []uint32{1, 3}},
		{"timer sweep without End-of-RIB", func(t *testing.T, tracker *staleTracker) []uint32 {
			tracker.PeerDown(testPeer)
			tracker.Path(testPeer, testEndpoint, "node-a", withdrawal(1))
			tracker.Path(testPeer, testEndpoint, "node-b", withdrawal(2))
			generation := tracker.PeerUp(testPeer)
			tracker.Path(testPeer, testEndpoint, "node-a", announcement(1))
			return sweptIDs(tracker.Sweep(testPeer, generation))
		}, []uint32{2}},
		{"in-session withdrawal is forwarded at once", func(t *testing.T, tracker *staleTracker) []uint32 {
			tracker.PeerUp(testPeer)
			mustBe(t, true, tracker.Path(testPeer, testEndpoint, "node-a", withdrawal(1)))
			mustBe(t, 0, tracker.StaleCount(testPeer))
			return sweptIDs(tracker.Sweep(testPeer, 0))
		}, []uint32{}},
		{"double flap keeps the union and withdraws once", func(t *testing.T, tracker *staleTracker) []uint32 {
			tracker.PeerDown(testPeer)
			tracker.Path(testPeer, testEndpoint, "node-a", withdrawal(1))
			tracker.Path(testPeer, testEndpoint, "node-b", withdrawal(2))
			tracker.PeerUp(testPeer)
			tracker.Path(testPeer, testEndpoint, "node-a", announcement(1))
			tracker.PeerDown(testPeer)
			tracker.Path(testPeer, testEndpoint, "node-a", withdrawal(1))
			tracker.PeerUp(testPeer)
			first := sweptIDs(tracker.Sweep(testPeer, 0))
			mustBe(t, []uint32{1, 2}, first)
			return sweptIDs(tracker.Sweep(testPeer, 0))
		}, []uint32{}},
		{"timer of an earlier session does not sweep a later one", func(t *testing.T, tracker *staleTracker) []uint32 {
			tracker.PeerDown(testPeer)
			tracker.Path(testPeer, testEndpoint, "node-a", withdrawal(1))
			oldGeneration := tracker.PeerUp(testPeer)
			tracker.PeerDown(testPeer)
			mustBe(t, []uint32{}, sweptIDs(tracker.Sweep(testPeer, oldGeneration)))
			tracker.PeerUp(testPeer)
			return sweptIDs(tracker.Sweep(testPeer, oldGeneration))
		}, []uint32{}},
		{"announcement while down does not crash and clears the key", func(t *testing.T, tracker *staleTracker) []uint32 {
			tracker.PeerDown(testPeer)
			tracker.Path(testPeer, testEndpoint, "node-a", withdrawal(1))
			mustBe(t, true, tracker.Path(testPeer, testEndpoint, "node-a", announcement(1)))
			tracker.PeerUp(testPeer)
			return sweptIDs(tracker.Sweep(testPeer, 0))
		}, []uint32{}},
		{"peers of different watchers are tracked separately", func(t *testing.T, tracker *staleTracker) []uint32 {
			tracker.PeerDown(testPeer)
			tracker.Path(testPeer, testEndpoint, "node-a", withdrawal(1))
			mustBe(t, true, tracker.Path("192.0.2.3", "127.0.0.1:50052", "node-a", withdrawal(9)))
			tracker.PeerUp(testPeer)
			return sweptIDs(tracker.Sweep(testPeer, 0))
		}, []uint32{1}},
		{"route another peer of the same watcher announces is not withdrawn", func(t *testing.T, tracker *staleTracker) []uint32 {
			tracker.PeerDown(testPeer)
			tracker.Path(testPeer, testEndpoint, "node-a", withdrawal(1))
			tracker.Path(testPeer, testEndpoint, "node-b", withdrawal(2))
			mustBe(t, true, tracker.Path("192.0.2.3", testEndpoint, "node-a", announcement(9)))
			mustBe(t, true, tracker.Path("192.0.2.4", "127.0.0.1:50052", "node-b", announcement(8)))
			tracker.PeerUp(testPeer)
			return sweptIDs(tracker.Sweep(testPeer, 0))
		}, []uint32{2}},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			mustBe(t, test.want, test.run(t, newStaleTracker()))
		})
	}
}
