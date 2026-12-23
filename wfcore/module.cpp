// Python-modulen wfengine._wfcore (pybind11). Se wfengine/native.py för hur
// den används; där finns också Python-reserven om modulen inte är byggd.
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <string>
#include <vector>

#include "gaddag.hpp"
#include "movegen.hpp"

namespace py = pybind11;
using namespace wf;

namespace {

std::vector<uint8_t> bytes_vec(const py::bytes& b) {
    const std::string s = b;
    return std::vector<uint8_t>(s.begin(), s.end());
}

// Regler + färdiga Python-objekt för utdata (bokstäver och placeringstupler
// skapas en gång och återanvänds).
class Engine {
public:
    Engine(std::vector<std::string> letters, std::vector<int> values, int size, int start_r,
           int start_c, int bingo_tiles, int bingo_bonus) {
        if (letters.size() != values.size()) throw std::runtime_error("letters/values olika långa");
        R_.A = int(letters.size());
        R_.values = std::move(values);
        R_.size = size;
        R_.start_r = start_r;
        R_.start_c = start_c;
        R_.bingo_tiles = bingo_tiles;
        R_.bingo_bonus = bingo_bonus;
        for (const auto& l : letters) letters_.push_back(py::str(l));
        tuples_.resize(size_t(size) * size * R_.A * 2);
    }

    // cells/blanks/lm/wm: N*N byte (cells: 0 = tom, annars bokstav+1).
    // rack: A+1 byte med antal per bokstav, blanka sist.
    py::list scored_plays(const Graph& g, const py::bytes& cells, const py::bytes& blanks,
                          const py::bytes& lm, const py::bytes& wm, const py::bytes& rack) {
        if (g.A != R_.A) throw std::runtime_error("Ordgrafen har ett annat alfabet");
        Position p;
        p.N = R_.size;
        const auto c = bytes_vec(cells);
        const size_t NN = size_t(p.N) * p.N;
        if (c.size() != NN) throw std::runtime_error("Fel brädstorlek");
        p.cell.resize(NN);
        for (size_t i = 0; i < NN; ++i) p.cell[i] = int8_t(int(c[i]) - 1);
        p.blank = bytes_vec(blanks);
        p.lm = bytes_vec(lm);
        p.wm = bytes_vec(wm);
        const auto rk = bytes_vec(rack);
        std::vector<int> counts(rk.begin(), rk.end());
        if (int(counts.size()) != R_.A + 1) throw std::runtime_error("Fel handformat");

        std::vector<Move> moves;
        {
            py::gil_scoped_release nogil;
            moves.reserve(4096);
            Generator gen(g, R_, moves);
            gen.run(p, counts);
        }
        py::list out(moves.size());
        for (size_t k = 0; k < moves.size(); ++k) {
            const Move& m = moves[k];
            py::tuple pl(m.n);
            for (int j = 0; j < m.n; ++j) pl[j] = placement(m.r[j], m.c[j], m.letter[j], m.blank[j]);
            out[k] = py::make_tuple(m.score, std::move(pl));
        }
        return out;
    }

    // Bara antalet drag (för prestandamätning utan Python-objekt).
    size_t count_plays(const Graph& g, const py::bytes& cells, const py::bytes& blanks,
                       const py::bytes& lm, const py::bytes& wm, const py::bytes& rack) {
        Position p;
        p.N = R_.size;
        const auto c = bytes_vec(cells);
        p.cell.resize(c.size());
        for (size_t i = 0; i < c.size(); ++i) p.cell[i] = int8_t(int(c[i]) - 1);
        p.blank = bytes_vec(blanks);
        p.lm = bytes_vec(lm);
        p.wm = bytes_vec(wm);
        const auto rk = bytes_vec(rack);
        std::vector<int> counts(rk.begin(), rk.end());
        std::vector<Move> moves;
        py::gil_scoped_release nogil;
        Generator gen(g, R_, moves);
        gen.run(p, counts);
        return moves.size();
    }

private:
    Rules R_;
    std::vector<py::object> letters_;
    std::vector<py::object> tuples_;

    py::object placement(int r, int c, int letter, int blank) {
        const size_t i = ((size_t(r) * R_.size + c) * R_.A + letter) * 2 + blank;
        py::object& t = tuples_[i];
        if (!t) t = py::make_tuple(r, c, letters_[letter], bool(blank));
        return t;
    }
};

}  // namespace

PYBIND11_MODULE(_wfcore, m) {
    m.doc() = "Wordfeud-motorn i C++: GADDAG och draggenerering med poäng.";

    py::class_<Graph>(m, "Graph")
        .def_static("build", [](const py::bytes& data, int alphabet_size) {
            auto d = bytes_vec(data);
            py::gil_scoped_release nogil;
            return build_gaddag(d, alphabet_size);
        }, py::arg("data"), py::arg("alphabet_size"),
           "Bygger av ord kodade som bokstavsindex, vart och ett avslutat med 0xFF.")
        .def_static("load", [](const std::string& path) {
            py::gil_scoped_release nogil;
            return Graph::load(path);
        })
        .def("save", &Graph::save)
        .def_property_readonly("nodes", [](const Graph& g) { return g.nodes(); })
        .def_property_readonly("edges", [](const Graph& g) { return g.edges.size(); })
        .def_property_readonly("alphabet_size", [](const Graph& g) { return g.A; })
        .def("contains", [](const Graph& g, const std::vector<int>& word) {
            // Ordet finns om strängen rev(ord) leder till en slutnod.
            uint32_t n = g.root;
            for (size_t i = word.size(); i-- > 0 && n != NONE;) n = g.child(n, word[i]);
            return n != NONE && g.fin[n] != 0;
        });

    py::class_<Engine>(m, "Engine")
        .def(py::init<std::vector<std::string>, std::vector<int>, int, int, int, int, int>(),
             py::arg("letters"), py::arg("values"), py::arg("size"), py::arg("start_r"),
             py::arg("start_c"), py::arg("bingo_tiles"), py::arg("bingo_bonus"))
        .def("scored_plays", &Engine::scored_plays)
        .def("count_plays", &Engine::count_plays);
}
