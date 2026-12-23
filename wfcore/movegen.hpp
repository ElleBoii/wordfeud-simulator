// Draggenerering med GADDAG och poäng räknad under genereringen.
//
// Ska ge exakt samma dragmängd och poäng som wfengine/fastgen.py:
//   * poäng = (summa bokstavsvärden × bokstavsbonus) × ordbonus för nya rutor
//             + varje korsord + bingobonus när bingo_tiles brickor läggs,
//   * blank är värd 0,
//   * enbrickslag som bildar ord åt båda hållen räknas bara i det vågräta passet.
//
// Varje drag genereras från sin vänstraste ankarruta: åt vänster får man gå
// över lagda brickor och tomma rutor som inte är ankare, aldrig över ett annat
// ankare. Då hittas varje läggning exakt en gång per riktning.
#pragma once

#include <array>
#include <cstdint>
#include <vector>

#include "gaddag.hpp"

namespace wf {

constexpr int MAX_PLACED = 15;

struct Rules {
    int A = 0;
    int size = 15;
    int start_r = 7, start_c = 7;
    int bingo_tiles = 7, bingo_bonus = 40;
    std::vector<int> values;          // per bokstav
};

// Brädet i en riktning (vågrätt = som det är, lodrätt = transponerat).
struct Grid {
    int N = 0;
    std::vector<int8_t> cell;         // -1 tom, annars bokstav
    std::vector<int16_t> val;         // brickans värde (0 för blank)
    std::vector<uint8_t> lm, wm;      // bokstavs- och ordbonus
    std::vector<uint64_t> cross;      // tillåtna bokstäver (alla om inget korsord)
    std::vector<int32_t> xsum;        // korsordets brickvärden, -1 = inget korsord
    std::vector<uint8_t> anchor;
};

struct Move {
    int score = 0;
    int n = 0;
    std::array<uint8_t, MAX_PLACED> r{}, c{}, letter{}, blank{};
};

// Indata till genereringen, i brädets vanliga orientering.
struct Position {
    int N = 15;
    std::vector<int8_t> cell;         // -1 tom, annars bokstav
    std::vector<uint8_t> blank;       // 1 = blank bricka på brädet
    std::vector<uint8_t> lm, wm;
};

inline Grid make_grid(const Position& p, const Rules& R, const Graph& g, bool transposed) {
    const int N = p.N;
    Grid G;
    G.N = N;
    const size_t NN = size_t(N) * N;
    G.cell.assign(NN, -1);
    G.val.assign(NN, 0);
    G.lm.assign(NN, 1);
    G.wm.assign(NN, 1);
    for (int r = 0; r < N; ++r)
        for (int c = 0; c < N; ++c) {
            const size_t src = transposed ? size_t(c) * N + r : size_t(r) * N + c;
            const size_t dst = size_t(r) * N + c;
            G.cell[dst] = p.cell[src];
            G.val[dst] = p.cell[src] >= 0 && !p.blank[src] ? int16_t(R.values[p.cell[src]]) : 0;
            G.lm[dst] = p.lm[src];
            G.wm[dst] = p.wm[src];
        }
    const uint64_t all = (uint64_t(1) << R.A) - 1;
    G.cross.assign(NN, all);
    G.xsum.assign(NN, -1);
    G.anchor.assign(NN, 0);

    bool empty = true;
    for (int8_t x : G.cell) if (x >= 0) { empty = false; break; }
    if (empty) {
        const int sr = transposed ? R.start_c : R.start_r;
        const int sc = transposed ? R.start_r : R.start_c;
        G.anchor[size_t(sr) * N + sc] = 1;
        return G;
    }
    const int SEP = g.sep();
    int up[MAX_PLACED + 16], down[MAX_PLACED + 16];
    for (int r = 0; r < N; ++r)
        for (int c = 0; c < N; ++c) {
            const size_t i = size_t(r) * N + c;
            if (G.cell[i] >= 0) continue;
            const bool has_up = r > 0 && G.cell[i - N] >= 0;
            const bool has_down = r < N - 1 && G.cell[i + N] >= 0;
            const bool has_left = c > 0 && G.cell[i - 1] >= 0;
            const bool has_right = c < N - 1 && G.cell[i + 1] >= 0;
            if (has_up || has_down || has_left || has_right) G.anchor[i] = 1;
            if (!has_up && !has_down) continue;
            // Lodrätt korsord genom rutan: upp-delen (närmast först) och ned-delen.
            int nu = 0, nd = 0, s = 0;
            for (int rr = r - 1; rr >= 0 && G.cell[size_t(rr) * N + c] >= 0; --rr) {
                up[nu++] = G.cell[size_t(rr) * N + c];
                s += G.val[size_t(rr) * N + c];
            }
            for (int rr = r + 1; rr < N && G.cell[size_t(rr) * N + c] >= 0; ++rr) {
                down[nd++] = G.cell[size_t(rr) * N + c];
                s += G.val[size_t(rr) * N + c];
            }
            uint64_t ok = 0;
            uint64_t cand = g.mask[g.root] & all;
            while (cand) {
                const int x = std::countr_zero(cand);
                cand &= cand - 1;
                uint32_t n = g.child(g.root, x);           // GADDAG: x, upp-delen baklänges, SEP, ned-delen
                for (int k = 0; k < nu && n != NONE; ++k) n = g.child(n, up[k]);
                if (n == NONE) continue;
                if (nd > 0) {
                    n = g.child(n, SEP);
                    for (int k = 0; k < nd && n != NONE; ++k) n = g.child(n, down[k]);
                    if (n == NONE) continue;
                }
                if (g.fin[n]) ok |= uint64_t(1) << x;
            }
            G.cross[i] = ok;
            G.xsum[i] = s;
        }
    return G;
}

class Generator {
public:
    Generator(const Graph& g, const Rules& R, std::vector<Move>& out) : g_(g), R_(R), out_(out) {}

    // rack: antal per bokstav (A st) + blanka sist.
    void run(const Position& p, const std::vector<int>& rack) {
        counts_.assign(rack.begin(), rack.begin() + R_.A);
        blanks_ = rack[R_.A];
        left_ = blanks_;
        for (int x : counts_) left_ += x;
        if (left_ == 0) return;
        for (int t = 0; t < 2; ++t) {
            transposed_ = t == 1;
            G_ = make_grid(p, R_, g_, transposed_);
            const int N = G_.N;
            for (row_ = 0; row_ < N; ++row_)
                for (anchor_ = 0; anchor_ < N; ++anchor_)
                    if (G_.anchor[size_t(row_) * N + anchor_]) gen(anchor_, g_.root, false, 0, 1, 0);
        }
    }

private:
    const Graph& g_;
    const Rules& R_;
    std::vector<Move>& out_;
    Grid G_;
    std::vector<int> counts_;
    int blanks_ = 0, left_ = 0;
    bool transposed_ = false;
    int row_ = 0, anchor_ = 0;
    int np_ = 0;
    std::array<uint8_t, MAX_PLACED> pc_{}, pl_{}, pb_{};

    inline bool empty_at(int col) const { return G_.cell[size_t(row_) * G_.N + col] < 0; }

    void gen(int col, uint32_t node, bool right, int main, int mult, int cross) {
        const size_t i = size_t(row_) * G_.N + col;
        const int L = G_.cell[i];
        if (L >= 0) {                                    // lagd bricka: följ den
            const uint32_t ch = g_.child(node, L);
            if (ch != NONE) go_on(col, ch, right, main + G_.val[i], mult, cross);
            return;
        }
        if (left_ == 0 || np_ >= MAX_PLACED) return;
        uint64_t allowed = g_.mask[node] & G_.cross[i];
        if (!allowed) return;
        const int lm = G_.lm[i], wm = G_.wm[i], x = G_.xsum[i];
        while (allowed) {
            const int s = std::countr_zero(allowed);
            allowed &= allowed - 1;
            const uint32_t ch = g_.child(node, s);
            if (counts_[s] > 0) {
                const int v = R_.values[s] * lm;
                --counts_[s]; --left_;
                push(col, s, 0);
                go_on(col, ch, right, main + v, mult * wm, cross + (x >= 0 ? (x + v) * wm : 0));
                --np_;
                ++counts_[s]; ++left_;
            }
            if (blanks_ > 0) {
                --blanks_; --left_;
                push(col, s, 1);
                go_on(col, ch, right, main, mult * wm, cross + (x >= 0 ? x * wm : 0));
                --np_;
                ++blanks_; ++left_;
            }
        }
    }

    void go_on(int col, uint32_t node, bool right, int main, int mult, int cross) {
        const int N = G_.N;
        if (!right) {
            const bool left_free = col == 0 || empty_at(col - 1);
            const bool right_free = anchor_ == N - 1 || empty_at(anchor_ + 1);
            if (g_.fin[node] && left_free && right_free) record(main, mult, cross);
            if (col > 0) {
                const size_t li = size_t(row_) * N + col - 1;
                if (G_.cell[li] >= 0 || !G_.anchor[li]) gen(col - 1, node, false, main, mult, cross);
            }
            if (left_free && anchor_ + 1 < N) {
                const uint32_t s = g_.child(node, g_.sep());
                if (s != NONE) gen(anchor_ + 1, s, true, main, mult, cross);
            }
        } else {
            if (g_.fin[node] && (col == N - 1 || empty_at(col + 1))) record(main, mult, cross);
            if (col + 1 < N) gen(col + 1, node, true, main, mult, cross);
        }
    }

    inline void push(int col, int s, int b) {
        pc_[np_] = uint8_t(col);
        pl_[np_] = uint8_t(s);
        pb_[np_] = uint8_t(b);
        ++np_;
    }

    void record(int main, int mult, int cross) {
        if (np_ == 0) return;
        if (transposed_ && np_ == 1 && G_.xsum[size_t(row_) * G_.N + pc_[0]] >= 0) return;   // finns vågrätt
        Move m;
        m.n = np_;
        m.score = main * mult + cross + (np_ == R_.bingo_tiles ? R_.bingo_bonus : 0);
        // Sortera efter kolumn så att placeringarna kommer i ordning längs ordet.
        std::array<int, MAX_PLACED> idx{};
        for (int k = 0; k < np_; ++k) idx[k] = k;
        std::sort(idx.begin(), idx.begin() + np_, [&](int a, int b) { return pc_[a] < pc_[b]; });
        for (int k = 0; k < np_; ++k) {
            const int j = idx[k];
            m.r[k] = transposed_ ? pc_[j] : uint8_t(row_);
            m.c[k] = transposed_ ? uint8_t(row_) : pc_[j];
            m.letter[k] = pl_[j];
            m.blank[k] = pb_[j];
        }
        out_.push_back(m);
    }
};

}  // namespace wf
