#include "common.hpp"
#include "countries.hpp"
#include <icu.h>

namespace tracker {
static string utf8(const std::wstring& text) {
    if (text.empty()) return {};
    const int length = static_cast<int>(text.size());
    int n = WideCharToMultiByte(CP_UTF8, 0, text.data(), length, nullptr, 0, nullptr, nullptr);
    string s(n, '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.data(), length, s.data(), n, nullptr, nullptr);
    return s;
}

string trim(const string& s) {
    const auto begin = s.find_first_not_of(" \t\r\n");
    if (begin == string::npos) return {};
    return s.substr(begin, s.find_last_not_of(" \t\r\n") - begin + 1);
}

string fold(const string& s) {
    if (std::all_of(s.begin(), s.end(), [](unsigned char c) { return c < 128; })) {
        auto lower = s;
        for (auto& c : lower)
            if (c >= 'A' && c <= 'Z') c = static_cast<char>(c + 'a' - 'A');
        return lower;
    }
    // Full Unicode case folding also handles names such as Straße / STRASSE.
    UErrorCode error = U_ZERO_ERROR;
    static const std::unique_ptr<UCaseMap, decltype(&ucasemap_close)> map(
        ucasemap_open("", U_FOLD_CASE_DEFAULT, &error), ucasemap_close);
    if (!map || U_FAILURE(error)) throw std::runtime_error("Cannot initialize Unicode search.");
    const auto length = static_cast<int32_t>(s.size());
    auto n = ucasemap_utf8FoldCase(map.get(), nullptr, 0, s.data(), length, &error);
    if (error != U_BUFFER_OVERFLOW_ERROR) throw std::runtime_error("Cannot normalize search text.");
    error = U_ZERO_ERROR;
    string result(n, '\0');
    ucasemap_utf8FoldCase(map.get(), result.data(), n, s.data(), length, &error);
    if (U_FAILURE(error)) throw std::runtime_error("Cannot normalize search text.");
    return result;
}

string normalize(string s) {
    std::replace(s.begin(), s.end(), '-', ' ');
    std::istringstream in(fold(s));
    string result, part;
    while (in >> part) {
        if (!result.empty()) result += ' ';
        result += part;
    }
    return result;
}

string prompt(const string& label) {
    cout << '\n' << label << " > " << std::flush;
    HANDLE input = GetStdHandle(STD_INPUT_HANDLE);
    DWORD mode;
    string line;
    if (GetConsoleMode(input, &mode)) {
        std::wstring wide;
        wchar_t buf[512];
        do {
            DWORD n;
            if (!ReadConsoleW(input, buf, 512, &n, nullptr) || !n) return "exit";
            wide.append(buf, n);
        } while (wide.back() != L'\n');
        line = utf8(wide);
    } else if (!std::getline(std::cin, line)) {
        return "exit";
    }
    if (line.compare(0, 3, "\xef\xbb\xbf") == 0) line.erase(0, 3);
    return trim(line);
}

std::pair<string, string> split(const string& input) {
    const auto pos = input.find_first_of(" \t");
    return {fold(input.substr(0, pos)), pos == string::npos ? "" : trim(input.substr(pos))};
}

bool digits(const string& s) {
    return !s.empty() && s.find_first_not_of("0123456789") == string::npos;
}

bool quit(const string& cmd) { return cmd == "exit" || cmd == "quit" || cmd == "q"; }

bool movePage(const string& cmd, size_t& start, size_t count) {
    if (cmd == "next" && start + PageSize < count) start += PageSize;
    else if (cmd != "next" && start >= PageSize) start -= PageSize;
    else {
        cout << "Page unavailable.\n";
        return false;
    }
    return true;
}

string country(const string& code) {
    if (code.empty()) return "Unknown";
    const auto it = Countries.find(code);
    return it == Countries.end() ? code : it->second;
}

string source(const string& site) {
    if (site == "global") return "Global";
    if (site == "pointercrate") return "Pointercrate";
    return site == "aredl" ? "AREDL" : site;
}

string location(const Level& l) {
    auto rank = l.rank ? "#" + to_string(l.rank) : "Archived";
    auto badge = l.pointer ? "  [Pointercrate #" + to_string(l.pointer) + "]" : "";
    return rank + "  " + l.name + "  ·  GD ID " + to_string(l.gd) + badge;
}

void showCountries(const vector<string>& values) {
    std::map<string, size_t> counts;
    vector<string> order;
    for (const auto& name : values)
        if (!counts[name]++) order.push_back(name);
    std::stable_sort(order.begin(), order.end(), [&](const string& a, const string& b) {
        return counts.at(a) > counts.at(b);
    });
    cout << "Total victors — " << values.size() << '\n';
    for (const auto& name : order)
        cout << std::left << std::setw(28) << name << std::right << std::setw(6) << counts.at(name) << '\n';
}
} // namespace tracker
