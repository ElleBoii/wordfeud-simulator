// GADDAG: ordgraf för draggenerering (Gordon 1994).
//
// Varje ord w med längd n lagras som n strängar, en per "ankarposition" k = 1..n:
//     rev(w[0..k)) + SEP + w[k..n)      (för k = n utelämnas SEP)
// Från en ankarruta kan man alltså först gå åt vänster (baklänges) och sedan,
// via SEP, åt höger. Strängarna sorteras och minimeras inkrementellt
// (Daciuk m.fl. 2000), så lika delträd delas.
//
// Symboler: bokstäver 0..A-1 (index i alfabetet), SEP = A. Varje nod har en
// 64-bitars mask över sina utgående symboler; barnen ligger i symbolordning i
// `edges`, så barn = edges[first + popcount(mask & lägre bitar)].
#pragma once

#include <algorithm>
#include <bit>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <stdexcept>
#include <string>
#include <vector>

namespace wf {

constexpr uint32_t NONE = 0xFFFFFFFFu;
constexpr int MAX_LETTERS = 62;   // bokstäver + SEP måste rymmas i 64 bitar

struct Graph {
    int A = 0;                       // antal bokstäver; SEP = A
    uint32_t root = 0;
    std::vector<uint64_t> mask;      // per nod
    std::vector<uint32_t> first;     // per nod: första kantens index
    std::vector<uint8_t> fin;        // per nod: ett ord slutar här
    std::vector<uint32_t> edges;     // målnoder, i symbolordning per nod

    int sep() const { return A; }
    size_t nodes() const { return mask.size(); }

    inline uint32_t child(uint32_t n, int s) const {
        const uint64_t m = mask[n];
        if (!((m >> s) & 1u)) return NONE;
        return edges[first[n] + std::popcount(m & ((uint64_t(1) << s) - 1))];
    }

    // --- lagring på disk (samma maskin: little-endian) ---
    void save(const std::string& path) const {
        FILE* f = std::fopen(path.c_str(), "wb");
        if (!f) throw std::runtime_error("Kan inte skriva " + path);
        const uint32_t head[6] = {0x44474657u /* "WFGD" */, 1u, uint32_t(A), root,
                                  uint32_t(mask.size()), uint32_t(edges.size())};
        bool ok = std::fwrite(head, sizeof head, 1, f) == 1;
        ok = ok && std::fwrite(mask.data(), sizeof(uint64_t), mask.size(), f) == mask.size();
        ok = ok && std::fwrite(first.data(), sizeof(uint32_t), first.size(), f) == first.size();
        ok = ok && std::fwrite(fin.data(), 1, fin.size(), f) == fin.size();
        ok = ok && std::fwrite(edges.data(), sizeof(uint32_t), edges.size(), f) == edges.size();
        std::fclose(f);
        if (!ok) throw std::runtime_error("Fel vid skrivning av " + path);
    }

    static Graph load(const std::string& path) {
        FILE* f = std::fopen(path.c_str(), "rb");
        if (!f) throw std::runtime_error("Kan inte läsa " + path);
        uint32_t head[6];
        Graph g;
        bool ok = std::fread(head, sizeof head, 1, f) == 1 && head[0] == 0x44474657u && head[1] == 1u;
        if (ok) {
            g.A = int(head[2]);
            g.root = head[3];
            g.mask.resize(head[4]);
            g.first.resize(head[4]);
            g.fin.resize(head[4]);
            g.edges.resize(head[5]);
            ok = std::fread(g.mask.data(), sizeof(uint64_t), g.mask.size(), f) == g.mask.size()
                 && std::fread(g.first.data(), sizeof(uint32_t), g.first.size(), f) == g.first.size()
                 && std::fread(g.fin.data(), 1, g.fin.size(), f) == g.fin.size()
                 && std::fread(g.edges.data(), sizeof(uint32_t), g.edges.size(), f) == g.edges.size();
        }
        std::fclose(f);
        if (!ok) throw std::runtime_error("Ogiltig GADDAG-fil " + path);
        return g;
    }
};

// Inkrementell minimering av sorterade strängar. Bara noderna längs den senast
// tillagda strängen är ofärdiga; alla andra är redan kanoniska och lagras
// direkt i grafens platta arrayer.
class Builder {
public:
    explicit Builder(int A) {
        if (A < 1 || A > MAX_LETTERS) throw std::runtime_error("Alfabetet är för stort");
        g_.A = A;
        path_.emplace_back();
        table_.assign(1u << 16, NONE);
    }

    // Strängarna måste komma i strikt stigande ordning.
    void add(const uint8_t* s, size_t n) {
        size_t common = 0;
        while (common < prev_.size() && common < n && prev_[common] == s[common]) ++common;
        minimize(common);
        for (size_t j = common; j < n; ++j) path_.emplace_back();
        path_.back().fin = true;
        prev_.assign(s, s + n);
    }

    Graph finish() {
        minimize(0);
        g_.root = canon(path_[0]);
        return std::move(g_);
    }

private:
    struct Temp {
        bool fin = false;
        uint64_t mask = 0;
        std::vector<uint32_t> tg;
    };

    Graph g_;
    std::vector<Temp> path_;          // path_[i] = nod efter prev_[0..i)
    std::vector<uint8_t> prev_;
    std::vector<uint32_t> table_;     // öppen adressering: nod-id eller NONE
    size_t used_ = 0;

    static uint64_t mix(uint64_t h, uint64_t x) {
        h ^= x + 0x9E3779B97F4A7C15ull + (h << 6) + (h >> 2);
        return h;
    }
    static uint64_t hash_of(bool fin, uint64_t mask, const uint32_t* tg, size_t n) {
        uint64_t h = mix(fin ? 1469598103934665603ull : 1099511628211ull, mask);
        for (size_t i = 0; i < n; ++i) h = mix(h, tg[i]);
        return h;
    }
    uint64_t hash_id(uint32_t id) const {
        const size_t n = std::popcount(g_.mask[id]);
        return hash_of(g_.fin[id] != 0, g_.mask[id], g_.edges.data() + g_.first[id], n);
    }
    bool same(uint32_t id, const Temp& t) const {
        if ((g_.fin[id] != 0) != t.fin || g_.mask[id] != t.mask) return false;
        return std::equal(t.tg.begin(), t.tg.end(), g_.edges.begin() + g_.first[id]);
    }

    void grow() {
        std::vector<uint32_t> old(table_.size() * 2, NONE);
        old.swap(table_);
        const size_t m = table_.size() - 1;
        for (uint32_t id : old) {
            if (id == NONE) continue;
            size_t i = hash_id(id) & m;
            while (table_[i] != NONE) i = (i + 1) & m;
            table_[i] = id;
        }
    }

    uint32_t canon(const Temp& t) {
        const size_t m = table_.size() - 1;
        size_t i = hash_of(t.fin, t.mask, t.tg.data(), t.tg.size()) & m;
        while (table_[i] != NONE) {
            if (same(table_[i], t)) return table_[i];
            i = (i + 1) & m;
        }
        const uint32_t id = uint32_t(g_.mask.size());
        g_.mask.push_back(t.mask);
        g_.first.push_back(uint32_t(g_.edges.size()));
        g_.fin.push_back(t.fin ? 1 : 0);
        g_.edges.insert(g_.edges.end(), t.tg.begin(), t.tg.end());
        table_[i] = id;
        if (++used_ * 2 > table_.size()) grow();
        return id;
    }

    // Gör noderna djupare än down_to kanoniska och koppla dem till föräldern.
    void minimize(size_t down_to) {
        while (path_.size() > down_to + 1) {
            const uint32_t id = canon(path_.back());
            path_.pop_back();
            Temp& p = path_.back();
            const int sym = prev_[path_.size() - 1];
            p.mask |= uint64_t(1) << sym;
            p.tg.push_back(id);
        }
    }
};

// Bygger en GADDAG av ord givna som bokstavsindex (0..A-1).
// `data` = orden efter varandra, vart och ett avslutat med 0xFF.
inline Graph build_gaddag(const std::vector<uint8_t>& data, int A) {
    const uint8_t SEP = uint8_t(A);
    // En pool per första symbol (bokstaven vid ankaret), sorteras var för sig.
    std::vector<std::vector<uint8_t>> pools(A);
    std::vector<std::vector<uint32_t>> offs(A);
    std::vector<uint8_t> w;
    w.reserve(64);
    auto flush = [&]() {
        const size_t n = w.size();
        if (n == 0) return;
        if (n > 250) throw std::runtime_error("För långt ord");
        for (size_t k = 1; k <= n; ++k) {
            const int lead = w[k - 1];
            auto& pool = pools[lead];
            offs[lead].push_back(uint32_t(pool.size()));
            const size_t len = k + (k < n ? 1 + (n - k) : 0);
            pool.push_back(uint8_t(len));
            for (size_t i = k; i-- > 0;) pool.push_back(w[i]);
            if (k < n) {
                pool.push_back(SEP);
                for (size_t i = k; i < n; ++i) pool.push_back(w[i]);
            }
        }
        w.clear();
    };
    for (uint8_t b : data) {
        if (b == 0xFF) { flush(); continue; }
        if (b >= A) throw std::runtime_error("Okänd bokstav i ordlistan");
        w.push_back(b);
    }
    flush();

    Builder builder(A);
    for (int s = 0; s < A; ++s) {
        const auto& pool = pools[s];
        auto& off = offs[s];
        std::sort(off.begin(), off.end(), [&](uint32_t a, uint32_t b) {
            const uint8_t* pa = pool.data() + a;
            const uint8_t* pb = pool.data() + b;
            const size_t la = *pa++, lb = *pb++;
            const int r = std::memcmp(pa, pb, std::min(la, lb));
            return r != 0 ? r < 0 : la < lb;
        });
        const uint8_t* last = nullptr;           // per grupp (gamla pooler frigörs)
        size_t last_len = 0;
        for (uint32_t o : off) {
            const uint8_t* p = pool.data() + o;
            const size_t len = *p++;
            if (last && len == last_len && std::memcmp(p, last, len) == 0) continue;   // dubblett
            builder.add(p, len);
            last = p;
            last_len = len;
        }
        std::vector<uint8_t>().swap(pools[s]);   // frigör minnet direkt
        std::vector<uint32_t>().swap(off);
    }
    return builder.finish();
}

}  // namespace wf
