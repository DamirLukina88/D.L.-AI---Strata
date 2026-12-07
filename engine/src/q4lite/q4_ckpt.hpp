// src/q4lite/q4_ckpt.hpp - prompt checkpoints of the serve loop (--prompt-cache N).
//
// The engine keeps one resident prompt and reuses it only when the next prompt extends it exactly: the GatedDeltaNet state cannot be rewound, so any other
// prompt is read from position 0.  A checkpoint is the engine's whole sequence state at a position p (Q4Engine::ckpt_save: GDN state and conv history, PLE
// history, indexer tail and spare; with kv also the K / V cells and pooled indexer rows [0, p)) copied to host memory, bit-exact.  A prompt whose first p
// tokens equal a checkpoint's starts reading at p.
//
// Roots: the 2nd and 3rd occurrence of the mark token (<|im_start|>) of a prompt: the end of the first system message (reasoning level + tools) and the end of
// the second (a client's own system prompt).  A chat client's conversations share them, so a new conversation reads only from its first user message.  Roots
// carry their K / V cells (the resident cells belong to another conversation by then).  The prompt is read in chunks split at the roots, so a prompt read from 0
// and one resumed from a root run the same chunks from there on.
//
// Turn and periodic points: the last mark of a prompt (the generation's header: a retry, or a client that renders the last reply differently, reads only
// from there) and every --prompt-cache-every tokens (absolute positions).  They carry no K / V cells: they rely on the resident ones, so a request that
// rewrites cells below one of them (it reads from an earlier position, or its tokens leave the checkpoint's path) drops it.  A checkpoint with its cells
// is always loaded with them, so it never depends on which read wrote the resident cells.
//
// Parking: a request that leaves the resident conversation (it shares only a root with it, or nothing) first saves that conversation's state with
// its cells, at its end (the prompt and the reply the client will send back), so the conversation's next turn reads only what is new.  Not when the
// request goes on from a point of the resident conversation (a retry), nor when a checkpoint with cells already lies within 1024 tokens of its end.
// The conversation's turn and periodic checkpoints then take their cells from the parked state (cells_from) instead of the resident ones, so a client
// that sends the reply back differently (a tool call dropped, thinking stripped) still resumes at the turn: the parked cells, then the turn's state.
//
// Pictures: an entry keeps the pictures that start below its position (PicSpan: start, length, hash of the rows and M-RoPE positions).  It matches a prompt only
// when those are the prompt's pictures as well as its tokens (every picture is the same <|image_pad|> id), so a text request never matches a picture entry,
// and picture conversations are checkpointed and parked like text ones.
//
// Eviction: over the count (--prompt-cache), the bytes (--ckpt-ram-mib) or below the free memory floor (MemAvailable 2.5 GiB after the copy), the least
// recently used turn / periodic / parked checkpoint goes, then the least recently used root.
#pragma once

#include "q4_engine.hpp"

#include <cuda_runtime.h>

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <vector>

namespace strata::q4lite {

struct CkptCfg {
    int max_n = 0;                      // --prompt-cache N: checkpoints kept (0 = off: the serve loop as it was)
    uint64_t ram_bytes = 1ull << 30;    // --ckpt-ram-mib
    int mark = 248045;                  // <|im_start|>
    std::vector<int> roots = {2, 3};    // the occurrences of the mark that are root points
    int every = 8192;                   // --prompt-cache-every: periodic points (0 = none)
    int park_min = 1024;                // parking: only when it saves more than this many tokens over the best checkpoint with cells
    uint64_t mem_floor = 2560ull << 20; // MemAvailable left after a copy
    bool on() const { return max_n > 0 && ram_bytes > 0; }
};

// Prefix reuse for conversations with pictures.  Every picture is the same <|image_pad|> id, so equal token ids do not say the pictures are equal.  What the resident state holds is
// remembered per picture: where it starts, how long it is, and a hash of its rows and M-RoPE positions.  A request continues the state only when its pictures below the resident position are exactly
// those; the positions of every resident cell are then the same as a full read would give (the table past a picture continues with its delta, q4_vision.hpp).
struct PicSpan {
    int start = 0, len = 0;
    uint64_t hash = 0;
    bool operator==(const PicSpan& o) const { return start == o.start && len == o.len && hash == o.hash; }
};
inline uint64_t fnv1a(uint64_t h, const void* p, size_t n) {
    const unsigned char* b = static_cast<const unsigned char*>(p);
    for (size_t i = 0; i < n; ++i) { h ^= b[i]; h *= 1099511628211ull; }
    return h;
}
inline bool pics_match(const std::vector<PicSpan>& held, const std::vector<PicSpan>& now, int fed) {   // the pictures that start below position `fed` are the same
    size_t a = 0, b = 0;
    while (a < held.size() && held[a].start < fed) ++a;
    while (b < now.size() && now[b].start < fed) ++b;
    return a == b && std::equal(held.begin(), held.begin() + static_cast<std::ptrdiff_t>(a), now.begin());
}
inline std::vector<PicSpan> pics_below(const std::vector<PicSpan>& v, int p) {   // the pictures that start below p
    std::vector<PicSpan> o;
    for (const PicSpan& s : v) if (s.start < p) o.push_back(s);
    return o;
}

class CkptStore {
public:
    struct Entry {
        std::vector<int> ids;           // tokens [0, p)
        bool kv = false;                // carries its K / V cells (the roots)
        bool root = false;
        uint64_t id = 0;
        uint64_t cells_from = 0;        // a checkpoint without cells whose cells [0, p) are those of the parked entry with this id (0: the resident ones)
        void* mem = nullptr;
        size_t bytes = 0;
        bool pinned = false;
        uint64_t used = 0;
        std::vector<PicSpan> pics;      // the pictures that start below p
        int p() const { return static_cast<int>(ids.size()); }
    };

    explicit CkptStore(const CkptCfg& c) : cfg_(c) {}
    ~CkptStore() { for (Entry& e : v_) release(e); }
    CkptStore(const CkptStore&) = delete;
    CkptStore& operator=(const CkptStore&) = delete;

    bool on() const { return cfg_.on(); }
    const CkptCfg& cfg() const { return cfg_; }
    // the entry's tokens are ids[0, p) and its pictures are those of `pics` below p
    static bool on_path(const Entry& e, const int* ids, const std::vector<PicSpan>& pics) {
        return std::equal(e.ids.begin(), e.ids.end(), ids) && pics_match(e.pics, pics, e.p());
    }
    int count() const { return static_cast<int>(v_.size()); }
    uint64_t bytes() const { uint64_t n = 0; for (const Entry& e : v_) n += e.bytes; return n; }

    struct Point { int p; bool root; };
    // the points p of a prompt with from < p < T0 (a token is left to read after each), ascending: roots, the last mark, multiples of `every`
    std::vector<Point> points(const std::vector<int>& ids, int T0, int from) const {
        std::vector<Point> out;
        if (!on()) return out;
        int seen = 0, last = -1;
        for (int i = 0; i < T0; ++i) {
            if (ids[static_cast<size_t>(i)] != cfg_.mark) continue;
            ++seen;
            last = i;
            if (i > from && std::find(cfg_.roots.begin(), cfg_.roots.end(), seen) != cfg_.roots.end()) out.push_back({i, true});
        }
        auto add = [&](int p) {
            if (p <= from || p >= T0) return;
            for (const Point& q : out) if (q.p == p) return;
            out.push_back({p, false});
        };
        add(last);
        if (cfg_.every > 0) for (int p = cfg_.every; p < T0; p += cfg_.every) add(p);
        std::sort(out.begin(), out.end(), [](const Point& a, const Point& b) { return a.p < b.p; });
        return out;
    }

    // a request reads from `start` with the tokens ids[0, T0): the cells from `start` on are rewritten, so a checkpoint that relies on the resident cells
    // stays only when it lies at or below `start` on this prompt's path (start 0: every one of them goes)
    void drop_off_path(const std::vector<int>& ids, int T0, int start, const std::vector<PicSpan>& pics) {
        for (size_t i = v_.size(); i-- > 0;) {
            Entry& e = v_[i];
            if (e.kv || e.cells_from) continue;
            const bool keep = e.p() <= start && e.p() <= T0 && on_path(e, ids.data(), pics);
            if (!keep) erase_at(i);
        }
    }

    // the parked entry a checkpoint takes its cells from (null: none / the resident cells)
    Entry* donor(const Entry* e) {
        if (!e || !e->cells_from) return nullptr;
        for (Entry& d : v_) if (d.id == e->cells_from) return &d;
        return nullptr;
    }

    // after parking `parked` (the tokens ids[0, n)): the checkpoints without cells on that path take their cells from it
    void link_cells(const Entry* parked, const int* ids, int n, const std::vector<PicSpan>& pics) {
        if (!parked) return;
        for (Entry& e : v_) if (!e.kv && e.p() <= n && on_path(e, ids, pics)) e.cells_from = parked->id;
    }
    Entry* last() { return v_.empty() ? nullptr : &v_.back(); }

    // the checkpoint with the longest p < T0 whose tokens are the prompt's first p (null: none)
    Entry* best(const std::vector<int>& ids, int T0, const std::vector<PicSpan>& pics) {
        Entry* b = nullptr;
        for (Entry& e : v_) {
            const int p = e.p();
            if (p >= T0 || (b && p <= b->p())) continue;
            if (on_path(e, ids.data(), pics)) b = &e;
        }
        return b;
    }

    // the longest p of a checkpoint with its cells whose tokens are ids[0, p), p <= n (0: none)
    int best_kv_within(const int* ids, int n, const std::vector<PicSpan>& pics) const {
        int b = 0;
        for (const Entry& e : v_) if (e.kv && e.p() <= n && e.p() > b && on_path(e, ids, pics)) b = e.p();
        return b;
    }

    // parking again further along: the conversation's older parked states (cells, not roots, tokens a prefix of ids[0, n)) are superseded
    void drop_superseded(const int* ids, int n, const std::vector<PicSpan>& pics) {
        for (size_t i = v_.size(); i-- > 0;) {
            Entry& e = v_[i];
            if (e.kv && !e.root && e.p() < n && on_path(e, ids, pics)) erase_at(i);
        }
    }

    bool has(const int* ids, int p, const std::vector<PicSpan>& pics) const {
        for (const Entry& e : v_) if (e.p() == p && on_path(e, ids, pics)) return true;
        return false;
    }

    void touch(Entry* e) { if (e) e->used = ++clock_; }

    // saves the engine's state at E.pos() (== p) for the tokens ids[0, p); makes room first.  false + err: nothing was kept (the serve loop goes on without it)
    bool save(Q4Engine& E, const int* ids, int p, bool kv, bool root, const std::vector<PicSpan>& pics, std::string& err) {
        const size_t n = E.ckpt_bytes(p, kv);
        if (n == 0 || n > cfg_.ram_bytes) { err = "checkpoint larger than --ckpt-ram-mib"; return false; }
        while (!v_.empty() && (count() >= cfg_.max_n || bytes() + n > cfg_.ram_bytes || mem_available() < n + cfg_.mem_floor)) evict_one();
        if (mem_available() < n + cfg_.mem_floor) { err = "free memory below the floor (MemAvailable 2.5 GiB after the copy)"; return false; }
        Entry e;
        e.bytes = n;
        if (cudaHostAlloc(&e.mem, n, cudaHostAllocDefault) == cudaSuccess) e.pinned = true;   // pinned: the copies run at the bus speed
        else {
            cudaGetLastError();
            e.mem = std::malloc(n);   // pageable fallback (a lock limit): slower copies, same bits
            if (!e.mem) { err = "out of host memory"; return false; }
        }
        if (!E.ckpt_save(kv, e.mem, n, err)) { release(e); return false; }
        e.ids.assign(ids, ids + p);
        e.pics = pics_below(pics, p);
        e.kv = kv;
        e.root = root;
        e.used = ++clock_;
        e.id = ++next_id_;
        v_.push_back(std::move(e));
        return true;
    }

    bool last_pinned() const { return !v_.empty() && v_.back().pinned; }
    static uint64_t mem_available() {   // /proc/meminfo MemAvailable (no file: no limit)
        FILE* f = std::fopen("/proc/meminfo", "r");
        if (!f) return ~0ull;
        char line[256];
        unsigned long long kb = 0;
        bool got = false;
        while (std::fgets(line, sizeof line, f)) if (std::sscanf(line, "MemAvailable: %llu kB", &kb) == 1) { got = true; break; }
        std::fclose(f);
        return got ? kb * 1024ull : ~0ull;
    }

    void clear() { for (Entry& e : v_) release(e); v_.clear(); }
    std::vector<Entry>& entries() { return v_; }

private:
    void evict_one() {
        size_t k = v_.size();
        for (size_t i = 0; i < v_.size(); ++i)   // turn / periodic first, then roots; least recently used within each
            if (k == v_.size() || (v_[i].root < v_[k].root) || (v_[i].root == v_[k].root && v_[i].used < v_[k].used)) k = i;
        erase_at(k);
    }
    void erase_at(size_t k) {   // and the checkpoints that take their cells from it
        const uint64_t id = v_[k].id;
        release(v_[k]);
        v_.erase(v_.begin() + static_cast<std::ptrdiff_t>(k));
        for (size_t i = v_.size(); i-- > 0;) if (v_[i].cells_from == id) { release(v_[i]); v_.erase(v_.begin() + static_cast<std::ptrdiff_t>(i)); }
    }
    static void release(Entry& e) {
        if (!e.mem) return;
        if (e.pinned) cudaFreeHost(e.mem); else std::free(e.mem);
        e.mem = nullptr;
    }

    CkptCfg cfg_;
    std::vector<Entry> v_;
    uint64_t clock_ = 0, next_id_ = 0;
};

}  // namespace strata::q4lite
