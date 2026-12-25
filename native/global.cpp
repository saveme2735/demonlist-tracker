#include "common.hpp"
#include "countries.hpp"
#include <fstream>
#include <regex>

namespace tracker {
namespace {
struct Entry {
    string nick, profile, region, code, flag, video;
    Id percent;
};

struct Summary {
    Id id, rank;
    string name, url, verifier, profile, video, data;
};

struct Records {
    vector<Entry> full, partial;
};

string readFile(const fs::path& path) {
    std::ifstream input(path, std::ios::binary | std::ios::ate);
    if (!input) throw std::runtime_error("File not found — " + path.u8string());
    const auto size = input.tellg();
    if (size <= 0) throw std::runtime_error("The file contains no levels.");
    string contents(static_cast<size_t>(size), '\0');
    input.seekg(0);
    if (!input.read(contents.data(), size)) throw std::runtime_error("Could not read " + path.u8string());
    if (contents.compare(0, 3, "\xef\xbb\xbf") == 0) contents.erase(0, 3);
    return contents;
}

// Cached API rows may still use bare YouTube IDs or old link formats.
string videoUrl(string url) {
    url = trim(url);
    if (url.empty()) return {};
    url = url.substr(0, url.find_first_of(" \r\n\t"));
    for (size_t i = 0; (i = url.find("&amp;", i)) != string::npos; ++i) url.replace(i, 5, "&");
    static const std::regex nested(R"(^https?://(?:www\.)?youtube\.com/watch\?v=(?=https?://))", std::regex::icase);
    static const std::regex bare(R"(^([\w-]{11})(?:[?&](.*))?$)");
    static const std::regex youtube(R"(^(?:(?:www|m|music)\.)?youtu(?:be\.com|\.be)/)", std::regex::icase);
    static const std::regex slash(R"(^(https?://youtu\.be)([\w-]{11})(?=[?&#]|$))");
    static const std::regex amp(R"(^(https?://youtu\.be/[\w-]{11})&)");
    static const std::regex query(R"(([?&]v=[\w-]{11})\?)");
    static const std::regex site(R"(^https?://([^/?:#]+\.[^/?:#]+))", std::regex::icase);
    static const std::regex videoId(R"((?:[?&]v=|/shorts/|/live/|/embed/|/v/)[\w-]{11}(?:[?&#/]|$))");
    static const std::regex shortId(R"(//(?:www\.)?youtu\.be/[\w-]{11}(?:[?&#/]|$))", std::regex::icase);
    url = std::regex_replace(url, nested, "");
    std::smatch m;
    if (std::regex_match(url, m, bare))
        return "https://www.youtube.com/watch?v=" + m[1].str() + (m[2].length() ? "&" + m[2].str() : "");
    if (std::regex_search(url, youtube)) url = "https://" + url;
    url = std::regex_replace(std::regex_replace(std::regex_replace(url, slash, "$1/$2"), amp, "$1?"), query, "$1&");
    if (!std::regex_search(url, m, site)) return {};
    auto host = fold(m[1].str());
    if (host == "youtu.be" || host == "www.youtu.be")
        return std::regex_search(url, shortId) ? url : "";
    if (host == "youtube.com" || host == "www.youtube.com" || host == "m.youtube.com" ||
        host == "music.youtube.com" || host == "www.youtube-nocookie.com")
        return std::regex_search(url, videoId) ? url : "";
    return url;
}

vector<Summary> loadCatalog(const Database& json, const fs::path& file, bool partial) {
    auto data = readFile(file);
    const auto first = data.find_first_not_of(" \t\n\r");
    if (first == string::npos || data[first] != '[')
        throw std::runtime_error("Expected an array of levels in levels.json.");
    auto q = json.query(R"(
        SELECT json_extract(value,'$.id'),json_extract(value,'$.name'),
               json_extract(value,'$.position'),json_extract(value,'$.level_url'),
               json_extract(value,'$.verifier.nickname'),json_extract(value,'$.verifier.profile_url'),
               json_extract(value,'$.verification_url'),json_extract(value,'$.placement'),
               json_extract(value,'$.verifier.username'),json_extract(value,'$.verifier.user_id'),
               json_type(value,'$.completions'),json_type(value,'$.partial_progress'),value
        FROM json_each(?))", data);
    vector<Summary> levels;
    while (q.next()) {
        Summary level{q.number(0), q.number(2), q.text(1), q.text(3), q.text(4), q.text(5), q.text(6), {}};
        if (partial) {
            level.rank = q.number(7);
            level.url = "https://demonlist.org/classic/" + to_string(level.rank);
            level.verifier = q.text(8);
            level.profile = "https://demonlist.org/profile/" + q.text(9);
            level.video = videoUrl(level.video);
        } else {
            if (q.text(10) != "array" || q.text(11) != "array")
                throw std::runtime_error("Expected completions and partial_progress arrays.");
            level.data = q.text(12);
        }
        if (!level.id || !level.rank || level.name.empty() || level.url.empty() || level.profile.empty())
            throw std::runtime_error("Level " + to_string(levels.size()+1) + " does not match the expected export format.");
        levels.push_back(std::move(level));
    }
    if (levels.empty()) throw std::runtime_error("The file contains no levels.");
    std::stable_sort(levels.begin(), levels.end(), [](const Summary& a, const Summary& b) {
        return a.rank < b.rank;
    });
    return levels;
}

optional<Records> loadRecords(const Database& json, const Summary& level, const fs::path& cache) {
    Records records;
    if (level.data.empty()) {
        // Reopen for each lookup so the downloader can finish or replace its temporary file.
        Database db(cache);
        auto data = db.query("SELECT rows_json FROM records WHERE level_id=?", level.id);
        if (!data.next()) return nullopt;
        auto q = json.query(R"(
            SELECT json_extract(value,'$.user.username'),json_extract(value,'$.user.id'),
                   json_extract(value,'$.user.country'),json_extract(value,'$.video_url'),
                   json_extract(value,'$.percent') FROM json_each(?))", data.text(0));
        while (q.next()) {
            Entry e{q.text(0), "https://demonlist.org/profile/" + q.text(1), q.text(2, "Unknown"),
                    {}, {}, videoUrl(q.text(3)), q.number(4)};
            for (const auto& [code,name] : Countries) {
                if (name != e.region) continue;
                e.code = fold(code);
                e.flag = "https://demonlist.org/img/flags/" + e.code + ".svg";
                break;
            }
            (e.percent == 100 ? records.full : records.partial).push_back(std::move(e));
        }
    } else {
        for (const auto& [path, rows] : {std::pair{"$.completions", &records.full},
                                        std::pair{"$.partial_progress", &records.partial}}) {
            auto q = json.query(R"(
                SELECT json_extract(value,'$.nickname'),json_extract(value,'$.profile_url'),
                       json_extract(value,'$.country'),json_extract(value,'$.flag_url'),
                       json_extract(value,'$.video_url'),json_extract(value,'$.youtube_url'),
                       json_extract(value,'$.progress') FROM json_each(?,?))", level.data, string(path));
            while (q.next()) {
                auto flag = q.text(3);
                auto code = flag.substr(flag.find_last_of('/') + 1);
                rows->push_back({q.text(0), q.text(1), q.text(2, "Unknown"), code.substr(0,code.find('.')),
                                 flag, q.text(4, q.text(5)), q.number(6)});
            }
        }
    }
    return records;
}

void describe(const Summary& level, const Records& records) {
    cout << "\n#" << level.rank << "  " << level.name << "   ·   ID " << level.id
         << '\n' << level.url << "\nVerifier — " << level.verifier << "   " << level.profile
         << "\nVerification video — " << (level.video.empty() ? Missing : level.video)
         << "\nVictors — " << records.full.size() << "   ·   Partial records — " << records.partial.size() << '\n';
    if (!records.full.empty()) {
        const auto& e = records.full.front();
        cout << "First listed victor — " << e.nick << ' ' << (e.video.empty() ? Missing : e.video) << '\n';
    }
}

void details(const Entry& e) {
    cout << e.nick << "   ·   " << e.percent << "%   ·   " << e.region << "\nProfile — " << e.profile
         << "\nFlag — " << (e.flag.empty() ? Missing : e.flag)
         << "\nVideo — " << (e.video.empty() ? Missing : e.video) << '\n';
}

void page(const vector<const Entry*>& rows, size_t start) {
    if (rows.empty()) {
        cout << "No matching records.\n";
        return;
    }
    auto end = std::min(start + PageSize, rows.size());
    for (size_t i = start; i < end; ++i) {
        const auto& e = *rows[i];
        cout << std::setw(5) << i+1 << "  " << std::left << std::setw(24) << e.nick
             << std::right << ' ' << std::setw(3) << e.percent << "%   " << e.region << '\n';
    }
    cout << "Rows " << start+1 << "–" << end << " of " << rows.size()
         << ". Type '" << start+1 << "' to see the profile and video for line " << start+1 << ".\n";
    if (end < rows.size()) cout << "Type 'next' for the next page.\n";
}

Navigation commands(const Summary& level, const Records& records) {
    describe(level, records);
    cout << GlobalMenu << '\n';
    vector<const Entry*> rows;
    size_t start = 0;
    for (;;) {
        auto [cmd, arg] = split(prompt(level.name));
        if (cmd.empty()) continue;
        if (quit(cmd)) return {Action::Exit, {}};
        if (cmd == "update" && arg == "partial") return {Action::PartialUpdate, {}};
        if (cmd == "update" && (arg.empty() || arg == "full")) return {Action::Update, {}};
        if (cmd == "level" || cmd == "search") return {Action::Search, arg};
        if (cmd == "back" || cmd == "0") return {};
        if (cmd == "info") describe(level, records);
        else if (cmd == "countries") {
            vector<string> values;
            for (const auto& e : records.full) values.push_back(e.region);
            showCountries(values);
        } else if (cmd == "next" || cmd == "prev" || cmd == "previous") {
            if (movePage(cmd, start, rows.size())) page(rows, start);
        } else if (cmd == "victors" || cmd == "list" || cmd == "progress" || cmd == "player" || cmd == "country") {
            if ((cmd == "player" || cmd == "country") && arg.empty()) {
                cout << "Enter a player name or country after the command.\n";
                continue;
            }
            rows.clear();
            start = 0;
            const auto key = cmd == "country" ? normalize(arg) : fold(arg);
            for (const auto& e : cmd == "progress" ? records.partial : records.full) {
                if (cmd == "country" && normalize(e.region) != key && normalize(e.code) != key) continue;
                if (cmd == "player" && fold(e.nick).find(key) == string::npos) continue;
                rows.push_back(&e);
            }
            page(rows, start);
            if (rows.size() == 1) details(*rows.front());
        } else if (digits(cmd) && cmd.size() <= 9) {
            const auto n = std::stoul(cmd);
            if (n && n <= rows.size()) details(*rows[n-1]);
            else cout << GlobalMenu << '\n';
        } else cout << GlobalMenu << '\n';
    }
}

vector<const Summary*> search(const vector<Summary>& levels, const string& text) {
    vector<const Summary*> exact, partial;
    auto name = fold(text), key = normalize(text);
    bool byRank = text.front() == '#' && text.size() <= 10 && digits(text.substr(1));
    Id rank = byRank ? std::stoll(text.substr(1)) : 0;
    for (const auto& level : levels) {
        if (byRank) {
            if (rank == level.rank) exact.push_back(&level);
        } else if (fold(trim(level.name)) == name) exact.push_back(&level);
        else if (!key.empty() && normalize(level.name).find(key) != string::npos) partial.push_back(&level);
    }
    return exact.empty() ? partial : exact;
}
} // namespace

Action readGlobal(const fs::path& path, bool allowProgress) {
    const auto cache = path.parent_path() / ".demonlist-progress.sqlite3";
    const auto catalog = path.parent_path() / "catalog.json";
    Database json;
    vector<Summary> levels;
    fs::path loaded;
    fs::file_time_type version{};
    Navigation pending;
    while (pending.action == Action::Search) {
        const bool partial = !fs::is_regular_file(path);
        if (partial && !allowProgress) throw std::runtime_error("File not found — " + path.u8string());
        if (partial && (!fs::is_regular_file(cache) || !fs::is_regular_file(catalog))) {
            cout << "No local data yet. Type 'update' to download all three lists or 'exit' to quit.\n";
            auto key = fold(prompt("Search"));
            if (quit(key)) return Action::Exit;
            if (key == "update partial") return Action::PartialUpdate;
            if (key == "update" || key == "update full") return Action::Update;
            continue;
        }
        const auto& file = partial ? catalog : path;
        auto updated = fs::last_write_time(file);
        if (loaded != file || updated != version) {
            levels = loadCatalog(json, file, partial);
            loaded = file;
            version = updated;
            if (partial) {
                Database progress(cache);
                auto ready = progress.count("SELECT count(*) FROM records");
                cout << "Global Demonlist   ·   Download incomplete. Records are available for "
                     << ready << " of " << levels.size() << " levels.\n"
                     << "Run download.cmd to resume. Your next search will include newly downloaded records.\n";
            } else cout << "Global Demonlist   ·   Levels in file — " << levels.size() << '\n' << path.u8string() << '\n';
            if (allowProgress) cout << "Type 'update' to refresh all three lists.\n";
        }
        if (pending.query.empty()) {
            auto text = prompt("Level name or #rank ('exit' to quit)");
            if (quit(fold(text))) return Action::Exit;
            if (fold(text) == "update partial") return Action::PartialUpdate;
            if (fold(text) == "update" || fold(text) == "update full") return Action::Update;
            auto [cmd, arg] = split(text);
            pending.query = cmd == "level" || cmd == "search" ? arg : text;
            // Recheck the file after input, including a download that finished while we waited.
            continue;
        }
        auto hits = search(levels, pending.query);
        pending.query.clear();
        if (hits.empty()) cout << NotFound;
        else if (hits.size() > 1) {
            for (size_t i = 0; i < hits.size() && i < 20; ++i)
                cout << '#' << hits[i]->rank << "  " << hits[i]->name << '\n';
            if (hits.size() > 20) cout << "Showing the first 20 of " << hits.size() << ".\n";
            cout << "Refine the name or enter a rank prefixed with #.\n";
        } else {
            const auto& level = *hits.front();
            auto records = loadRecords(json, level, cache);
            if (!records) cout << '#' << level.rank << ' ' << level.name << " — Records have not been downloaded yet.\n";
            else pending = commands(level, *records);
        }
    }
    return pending.action;
}
} // namespace tracker
