// src/q4lite/q4_ckpt_disk.hpp - prompt checkpoints on disk (--ckpt-dir DIR), so an engine restart (the picture reader switching on or off, a model switch, an
// out-of-memory kill) does not empty the cache of q4_ckpt.hpp.
//
// What is saved: a conversation's state at its last turn point (the last <|im_start|> of its prompt), with its K / V cells: the RAM turn checkpoint plus the
// cells [0, p) of the resident state or of the conversation's parked state (Q4Engine::ckpt_with_cells: only the cells are copied, the resident state is untouched).
//
// When: after --ckpt-disk-idle-ms (2000) with no request, for the resident conversation and the parked ones whose turn point moved by at least --ckpt-disk-min
// (1024) tokens since their last file; and at QUIT, end of input and SIGTERM, before the engine exits (any move, within a time budget).
//
// The file (<hash of the tokens and pictures>.q4ck): a header (magic, version, the engine build id, the model files' identity, the checkpoint layout, p, the pictures,
// the token ids), padded to 4 KiB, then the blob.  Written under a temporary name on a writer thread, fsynced and renamed, so a crash leaves the old file or the
// new one.  A conversation's newer file replaces its older ones (those whose tokens and pictures are a prefix of it).  Over --ckpt-disk-mib (8192) the least
// recently used file goes first.
//
// At start the headers are read into an index; a file of another build, model or layout (or a torn one) is deleted.  A request restores a disk entry when it
// reaches more than 1,024 tokens past what RAM or the resident state offers: the blob is read into a temporary host buffer, loaded with its cells, and freed.
// A save or a restore that would leave less MemAvailable than the RAM store's floor (2.5 GiB) is skipped.
#pragma once

#include "q4_ckpt.hpp"

#include <dirent.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <thread>
#include <vector>

namespace strata::q4lite {

struct DiskCkptCfg {
    std::string dir;                        // --ckpt-dir (empty: off)
    uint64_t max_bytes = 8192ull << 20;     // --ckpt-disk-mib
    int idle_ms = 2000;                     // --ckpt-disk-idle-ms
    int min_tokens = 1024;                  // --ckpt-disk-min
    int margin = 1024;                      // a disk entry is restored only when it reaches more than this past RAM / the resident state
    double exit_budget_s = 12.0;            // saves at exit start only within this time (the Control waits 20 s after QUIT)
    uint64_t build_id = 0, model_id = 0;    // set by q4_main: a hash of the engine program, of the model files' identity and the KV options
    bool on() const { return !dir.empty() && max_bytes > 0; }
};

// identity helpers (q4_main): a 64-bit hash of a file's bytes / of its size, modification time and first and last MiB
inline uint64_t mix64(uint64_t h, uint64_t v) { h ^= v + 0x9e3779b97f4a7c15ull + (h << 6) + (h >> 2); h *= 0xff51afd7ed558ccdull; return h ^ (h >> 33); }
inline uint64_t hash_words(uint64_t h, const unsigned char* b, size_t n) {
    size_t i = 0;
    for (; i + 8 <= n; i += 8) { uint64_t w; std::memcpy(&w, b + i, 8); h = mix64(h, w); }
    for (; i < n; ++i) h = mix64(h, b[i]);
    return h;
}
inline uint64_t file_hash_all(const std::string& path) {
    const int fd = ::open(path.c_str(), O_RDONLY | O_CLOEXEC);
    if (fd < 0) return 0;
    std::vector<unsigned char> buf(4u << 20);
    uint64_t h = 0x51a7a0c4f11e0001ull;
    for (;;) {
        const ssize_t r = ::read(fd, buf.data(), buf.size());
        if (r <= 0) break;
        h = hash_words(h, buf.data(), static_cast<size_t>(r));
    }
    ::close(fd);
    return h;
}
inline uint64_t file_identity(const std::string& path) {
    struct stat st{};
    if (path.empty() || ::stat(path.c_str(), &st) != 0) return 0;
    uint64_t h = mix64(0x51a7a0c4f11e0002ull, static_cast<uint64_t>(st.st_size));
    h = mix64(h, static_cast<uint64_t>(st.st_mtim.tv_sec));
    h = mix64(h, static_cast<uint64_t>(st.st_mtim.tv_nsec));
    const int fd = ::open(path.c_str(), O_RDONLY | O_CLOEXEC);
    if (fd < 0) return h;
    std::vector<unsigned char> buf(1u << 20);
    ssize_t r = ::pread(fd, buf.data(), buf.size(), 0);
    if (r > 0) h = hash_words(h, buf.data(), static_cast<size_t>(r));
    const off_t tail = st.st_size > static_cast<off_t>(buf.size()) ? st.st_size - static_cast<off_t>(buf.size()) : 0;
    r = ::pread(fd, buf.data(), buf.size(), tail);
    if (r > 0) h = hash_words(h, buf.data(), static_cast<size_t>(r));
    ::close(fd);
    return h;
}

class DiskCkptStore {
public:
    struct Entry {
        std::string name;              // file name in the directory
        std::vector<int> ids;          // tokens [0, p)
        std::vector<PicSpan> pics;     // the pictures below p
        uint64_t blob_off = 0, blob_bytes = 0;
        uint64_t used = 0;             // modification time (s) at start, then a clock
        int p() const { return static_cast<int>(ids.size()); }
    };

    DiskCkptStore(const DiskCkptCfg& c, uint64_t mem_floor) : cfg_(c), floor_(mem_floor) {}
    ~DiskCkptStore() { wait(); }
    DiskCkptStore(const DiskCkptStore&) = delete;
    DiskCkptStore& operator=(const DiskCkptStore&) = delete;

    const DiskCkptCfg& cfg() const { return cfg_; }
    uint64_t bytes() const { uint64_t n = 0; for (const Entry& e : v_) n += e.blob_off + e.blob_bytes; return n; }
    int count() const { return static_cast<int>(v_.size()); }

    // reads the headers; deletes files of another build, model or layout, torn files and left-over temporary files.  blob_bytes(p): the engine's size of a blob with cells
    template <class F>
    void open(uint64_t layout_id, uint64_t bytes_per_token, int max_ctx, F&& blob_bytes) {
        layout_ = layout_id;
        bpt_ = bytes_per_token;
        ::mkdir(cfg_.dir.c_str(), 0700);
        DIR* d = ::opendir(cfg_.dir.c_str());
        if (!d) { std::fprintf(stderr, "q4-lite: disk checkpoints: cannot open %s: %s\n", cfg_.dir.c_str(), std::strerror(errno)); return; }
        int dropped = 0;
        std::vector<std::string> names;
        while (dirent* de = ::readdir(d)) {
            const std::string n = de->d_name;
            if (ends_with(n, ".q4ck.tmp")) { ::unlink(path(n).c_str()); ++dropped; }
            else if (ends_with(n, ".q4ck")) names.push_back(n);
        }
        ::closedir(d);
        for (const std::string& n : names) {
            Entry e;
            std::string why;
            if (!read_head(n, e, max_ctx, why) || e.blob_bytes != blob_bytes(e.p())) {
                if (why.empty()) why = "blob size";
                std::fprintf(stderr, "q4-lite: disk checkpoint %s dropped (%s)\n", n.c_str(), why.c_str());
                ::unlink(path(n).c_str());
                ++dropped;
                continue;
            }
            v_.push_back(std::move(e));
        }
        for (Entry& e : v_) clock_ = std::max(clock_, e.used);
        while (!v_.empty() && bytes() > cfg_.max_bytes) evict_one();
        std::fprintf(stderr, "q4-lite: disk checkpoints in %s: %d kept (%.0f MiB), %d dropped\n", cfg_.dir.c_str(), count(), bytes() / 1048576.0, dropped);
    }

    // the entry with the longest p < T0 on this prompt's path (tokens and pictures), null: none
    const Entry* best(const std::vector<int>& ids, int T0, const std::vector<PicSpan>& pics) const {
        const Entry* b = nullptr;
        for (const Entry& e : v_) {
            if (e.p() >= T0 || (b && e.p() <= b->p())) continue;
            if (std::equal(e.ids.begin(), e.ids.end(), ids.begin()) && pics_match(e.pics, pics, e.p())) b = &e;
        }
        return b;
    }
    // the longest p <= n of an entry on the path ids[0, n) (0: none)
    int best_within(const int* ids, int n, const std::vector<PicSpan>& pics) const {
        int b = 0;
        for (const Entry& e : v_) if (e.p() <= n && e.p() > b && std::equal(e.ids.begin(), e.ids.end(), ids) && pics_match(e.pics, pics, e.p())) b = e.p();
        return b;
    }

    // 0: loaded (E at e.p()); 1: skipped, the engine untouched (memory floor, a read error); 2: the load failed, the engine's state may be half written
    int load(Q4Engine& E, const Entry& e, std::string& err) {
        wait();
        const size_t n = static_cast<size_t>(e.blob_bytes);
        if (CkptStore::mem_available() < n + floor_) { err = "free memory below the floor (MemAvailable 2.5 GiB after the read)"; return 1; }
        void* buf = std::malloc(n);
        if (!buf) { err = "out of host memory"; return 1; }
        const int fd = ::open(path(e.name).c_str(), O_RDONLY | O_CLOEXEC);
        bool ok = fd >= 0;
        size_t got = 0;
        while (ok && got < n) {
            const ssize_t r = ::pread(fd, static_cast<char*>(buf) + got, n - got, static_cast<off_t>(e.blob_off + got));
            if (r <= 0) ok = false; else got += static_cast<size_t>(r);
        }
        if (fd >= 0) { ::posix_fadvise(fd, 0, 0, POSIX_FADV_DONTNEED); ::close(fd); }
        if (!ok) { std::free(buf); err = std::string("read ") + e.name + ": " + std::strerror(errno); drop(e.name); return 1; }
        const bool lok = Q4Engine::ckpt_pos(buf, n) == e.p() && E.ckpt_load(buf, n, true, err);
        std::free(buf);
        if (!lok) { if (err.empty()) err = "not a checkpoint at its position"; return 2; }
        touch(e.name);
        return 0;
    }

    // writes the blob (malloc'd, `n` bytes, a blob with cells at ids.size(); the store frees it) as this conversation's file on the writer thread.  false + err: nothing written
    bool submit(const std::vector<int>& ids, const std::vector<PicSpan>& pics, void* blob, size_t n, std::string& err) {
        wait();
        const int p = static_cast<int>(ids.size());
        const std::vector<PicSpan> pb = pics_below(pics, p);
        const std::string name = file_name(ids, pb);
        std::vector<unsigned char> head = make_head(ids, pb, n);
        const uint64_t total = head.size() + n;
        if (total > cfg_.max_bytes) { std::free(blob); err = "larger than --ckpt-disk-mib"; return false; }
        // the conversation's older files (prefixes of this one) are replaced
        std::vector<std::string> old;
        for (size_t i = v_.size(); i-- > 0;) {
            const Entry& e = v_[i];
            if (e.name == name || (e.p() < p && std::equal(e.ids.begin(), e.ids.end(), ids.begin()) && pics_match(e.pics, pb, e.p()))) {
                if (e.name != name) old.push_back(e.name);
                v_.erase(v_.begin() + static_cast<std::ptrdiff_t>(i));
            }
        }
        while (!v_.empty() && bytes() + total > cfg_.max_bytes) evict_one();
        struct statvfs fs{};
        if (::statvfs(cfg_.dir.c_str(), &fs) == 0 && static_cast<uint64_t>(fs.f_bavail) * fs.f_frsize < total + (1ull << 30)) {
            std::free(blob);
            err = "less than 1 GiB would be left on the disk";
            return false;
        }
        Entry e;
        e.name = name;
        e.ids = ids;
        e.pics = pb;
        e.blob_off = head.size();
        e.blob_bytes = n;
        e.used = ++clock_;
        v_.push_back(std::move(e));
        const std::string dst = path(name), tmp = dst + ".tmp", dir = cfg_.dir;
        std::vector<std::string> old_paths;
        for (const std::string& o : old) old_paths.push_back(path(o));
        writer_ = std::thread([head = std::move(head), blob, n, dst, tmp, dir, old_paths, p]() {
            const auto t0 = std::chrono::steady_clock::now();
            bool ok = false;
            const int fd = ::open(tmp.c_str(), O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
            if (fd >= 0) {
                ok = write_all(fd, head.data(), head.size()) && write_all(fd, blob, n) && ::fsync(fd) == 0;
                ::posix_fadvise(fd, 0, 0, POSIX_FADV_DONTNEED);
                ok = ::close(fd) == 0 && ok;
            }
            std::free(blob);
            if (ok) ok = ::rename(tmp.c_str(), dst.c_str()) == 0;
            if (ok) {
                const int dfd = ::open(dir.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
                if (dfd >= 0) { ::fsync(dfd); ::close(dfd); }
                for (const std::string& o : old_paths) ::unlink(o.c_str());
                const double s = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
                std::fprintf(stderr, "q4-lite: disk checkpoint %d written in %.2f s (%.0f MiB, %.0f MiB/s)\n", p, s, (head.size() + n) / 1048576.0, (head.size() + n) / 1048576.0 / std::max(1e-9, s));
            } else {
                std::fprintf(stderr, "q4-lite: disk checkpoint %d not written: %s\n", p, std::strerror(errno));
                ::unlink(tmp.c_str());
            }
        });
        return true;
    }

    void wait() { if (writer_.joinable()) writer_.join(); }

private:
    struct Head {   // 64 B
        char magic[8];
        uint32_t version, head_bytes;
        uint64_t build_id, model_id, layout_id, bytes_per_token;
        int32_t p, n_pics;
        uint64_t blob_bytes;
    };
    static_assert(sizeof(Head) == 64, "disk checkpoint header");
    static constexpr char kMagic[8] = {'Q', '4', 'C', 'K', 'D', 'S', 'K', '1'};
    static constexpr uint32_t kVersion = 1;

    std::string path(const std::string& n) const { return cfg_.dir + "/" + n; }
    static bool ends_with(const std::string& s, const char* t) { const size_t n = std::strlen(t); return s.size() >= n && s.compare(s.size() - n, n, t) == 0; }
    static bool write_all(int fd, const void* p, size_t n) {
        const char* c = static_cast<const char*>(p);
        while (n) {
            const ssize_t w = ::write(fd, c, n);
            if (w <= 0) return false;
            c += w;
            n -= static_cast<size_t>(w);
        }
        return true;
    }
    static std::string file_name(const std::vector<int>& ids, const std::vector<PicSpan>& pics) {
        uint64_t h = hash_words(0x51a7a0c4f11e0003ull, reinterpret_cast<const unsigned char*>(ids.data()), ids.size() * sizeof(int));
        for (const PicSpan& s : pics) { h = mix64(h, static_cast<uint64_t>(s.start)); h = mix64(h, static_cast<uint64_t>(s.len)); h = mix64(h, s.hash); }
        char b[32];
        std::snprintf(b, sizeof b, "%016llx.q4ck", static_cast<unsigned long long>(h));
        return b;
    }
    std::vector<unsigned char> make_head(const std::vector<int>& ids, const std::vector<PicSpan>& pics, size_t blob) const {
        const size_t raw = sizeof(Head) + pics.size() * 16 + ids.size() * sizeof(int32_t);
        const size_t hb = (raw + 4095) & ~static_cast<size_t>(4095);
        std::vector<unsigned char> h(hb, 0);
        Head hd{};
        std::memcpy(hd.magic, kMagic, 8);
        hd.version = kVersion;
        hd.head_bytes = static_cast<uint32_t>(hb);
        hd.build_id = cfg_.build_id;
        hd.model_id = cfg_.model_id;
        hd.layout_id = layout_;
        hd.bytes_per_token = bpt_;
        hd.p = static_cast<int32_t>(ids.size());
        hd.n_pics = static_cast<int32_t>(pics.size());
        hd.blob_bytes = blob;
        std::memcpy(h.data(), &hd, sizeof hd);
        size_t o = sizeof hd;
        for (const PicSpan& s : pics) {
            const int32_t se[2] = {s.start, s.len};
            std::memcpy(h.data() + o, se, 8);
            std::memcpy(h.data() + o + 8, &s.hash, 8);
            o += 16;
        }
        for (int t : ids) { const int32_t v = t; std::memcpy(h.data() + o, &v, 4); o += 4; }
        return h;
    }
    bool read_head(const std::string& n, Entry& e, int max_ctx, std::string& why) const {
        const int fd = ::open(path(n).c_str(), O_RDONLY | O_CLOEXEC);
        if (fd < 0) { why = std::strerror(errno); return false; }
        struct stat st{};
        ::fstat(fd, &st);
        Head hd{};
        bool ok = ::pread(fd, &hd, sizeof hd, 0) == static_cast<ssize_t>(sizeof hd);
        if (!ok || std::memcmp(hd.magic, kMagic, 8) != 0 || hd.version != kVersion) why = "not a checkpoint file of this version";
        else if (hd.build_id != cfg_.build_id) why = "another engine build";
        else if (hd.model_id != cfg_.model_id) why = "another model file or KV format";
        else if (hd.layout_id != layout_ || hd.bytes_per_token != bpt_) why = "another checkpoint layout";
        else if (hd.p < 1 || hd.p >= max_ctx || hd.n_pics < 0 || hd.n_pics > hd.p) why = "position outside the context";
        else if (static_cast<uint64_t>(st.st_size) != hd.head_bytes + hd.blob_bytes || hd.head_bytes < sizeof hd + static_cast<size_t>(hd.n_pics) * 16 + static_cast<size_t>(hd.p) * 4)
            why = "torn file";
        if (!why.empty()) { ::close(fd); return false; }
        std::vector<unsigned char> b(hd.head_bytes);
        ok = ::pread(fd, b.data(), b.size(), 0) == static_cast<ssize_t>(b.size());
        ::close(fd);
        if (!ok) { why = "short read"; return false; }
        size_t o = sizeof hd;
        for (int i = 0; i < hd.n_pics; ++i) {
            PicSpan s;
            int32_t se[2];
            std::memcpy(se, b.data() + o, 8);
            std::memcpy(&s.hash, b.data() + o + 8, 8);
            s.start = se[0];
            s.len = se[1];
            e.pics.push_back(s);
            o += 16;
        }
        e.ids.resize(static_cast<size_t>(hd.p));
        std::memcpy(e.ids.data(), b.data() + o, static_cast<size_t>(hd.p) * 4);
        e.name = n;
        e.blob_off = hd.head_bytes;
        e.blob_bytes = hd.blob_bytes;
        e.used = static_cast<uint64_t>(st.st_mtim.tv_sec);
        return true;
    }
    void touch(const std::string& name) { for (Entry& e : v_) if (e.name == name) e.used = ++clock_; }
    void drop(const std::string& name) {
        for (size_t i = 0; i < v_.size(); ++i) if (v_[i].name == name) { ::unlink(path(name).c_str()); v_.erase(v_.begin() + static_cast<std::ptrdiff_t>(i)); return; }
    }
    void evict_one() {
        size_t k = 0;
        for (size_t i = 1; i < v_.size(); ++i) if (v_[i].used < v_[k].used) k = i;
        std::fprintf(stderr, "q4-lite: disk checkpoint %d evicted (--ckpt-disk-mib)\n", v_[k].p());
        ::unlink(path(v_[k].name).c_str());
        v_.erase(v_.begin() + static_cast<std::ptrdiff_t>(k));
    }

    DiskCkptCfg cfg_;
    uint64_t floor_ = 0, layout_ = 0, bpt_ = 0, clock_ = 0;
    std::vector<Entry> v_;
    std::thread writer_;
};

}  // namespace strata::q4lite
