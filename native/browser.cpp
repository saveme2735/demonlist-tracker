#include "common.hpp"
#include "countries.hpp"
#include <set>
#include <unordered_map>

namespace tracker {
namespace {
struct Player {
    Id id;
    string nickname, region;
};

struct Row {
    Id player, gd, percent;
    bool verification;
    string subject, region;
};

Level readLevel(const Query& q) {
    return {q.number(0), q.text(1), q.number(2), q.number(3), q.number(4)};
}

vector<Level> findLevels(const Database& db, const string& text) {
    vector<Level> exact, partial;
    const auto [cmd, arg] = split(text);
    bool rank = text.front() == '#' && digits(text.substr(1));
    bool byId = cmd == "id" && !arg.empty();
    if (rank || byId || digits(text)) {
        auto q = db.query(rank ?
            "SELECT gd_id,name,position,pointer_position,global_id FROM levels WHERE position=?" :
            "SELECT gd_id,name,position,pointer_position,global_id FROM levels WHERE gd_id=?",
            rank ? text.substr(1) : byId ? arg : text);
        while (q.next()) exact.push_back(readLevel(q));
        if (rank || byId || !exact.empty()) return exact;
    }
    auto q = db.query("SELECT gd_id,name,position,pointer_position,global_id FROM levels "
                      "ORDER BY position IS NULL,position,gd_id");
    const auto key = normalize(text), name = fold(text);
    while (q.next()) {
        auto l = readLevel(q);
        if (fold(trim(l.name)) == name) exact.push_back(l);
        else if (!key.empty() && normalize(l.name).find(key) != string::npos) partial.push_back(l);
    }
    return exact.empty() ? partial : exact;
}

vector<Player> findPeople(const Database& db, const string& text, Id level = 0) {
    vector<Player> exact, partial;
    if (!level && text.front() == '@' && digits(text.substr(1))) {
        auto q = db.query("SELECT id,nickname,country FROM players WHERE id="
                          "(SELECT coalesce(redirect_to,id) FROM players WHERE id=?)", text.substr(1));
        if (q.next()) exact.push_back({q.number(0), q.text(1), q.text(2)});
        return exact;
    }
    const string sql = R"(
        SELECT p.id,p.nickname,p.country,json_extract(j.value,'$.name'),json_extract(j.value,'$.username')
        FROM players p, json_each(p.profiles) j WHERE p.redirect_to IS NULL )";
    auto q = level
        ? db.query((sql + "AND p.id IN (SELECT player_id FROM achievements WHERE gd_id=? AND progress=100) ORDER BY p.id").c_str(), level)
        : db.query((sql + "ORDER BY p.id").c_str());
    auto key = fold(text);
    while (q.next()) {
        auto name = fold(q.text(3)), login = fold(q.text(4));
        bool match = !level && (name == key || login == key);
        if (!match && name.find(key) == string::npos && login.find(key) == string::npos) continue;
        auto& hits = match ? exact : partial;
        if (hits.empty() || hits.back().id != q.number(0))
            hits.push_back({q.number(0), q.text(1), q.text(2)});
    }
    return exact.empty() ? partial : exact;
}

void stats(const Database& db) {
    // Use a sequential scan instead of random reads through the remote ID index.
    auto q = db.query("SELECT source,count(DISTINCT gd_id),count(*) FROM confirmations NOT INDEXED "
                      "GROUP BY source ORDER BY source");
    while (q.next())
        cout << source(q.text(0)) << " — " << q.number(1) << " levels with records, "
             << q.number(2) << " confirmations.\n";
    cout << "Players — " << db.count("SELECT count(*) FROM players WHERE redirect_to IS NULL")
         << ". Achievements including partial progress — " << db.count("SELECT count(*) FROM achievements")
         << ".\nConflicting matches to review — " << db.count("SELECT count(*) FROM conflicts") << '\n';
}

void archive(const Database& db) {
    auto q = db.query(R"(
        SELECT h.global_id,h.name,max(h.date),l.gd_id FROM global_history h
        LEFT JOIN levels l ON l.global_id=h.global_id WHERE l.position IS NULL
        GROUP BY h.global_id ORDER BY h.name)");
    while (q.next())
        cout << q.text(1) << " · Global ID " << q.number(0) << " · GD ID " << q.text(3, "unknown")
             << " · " << q.text(2).substr(0,10) << '\n';
    auto other = db.query("SELECT gd_id,name,position,pointer_position,global_id FROM levels "
                          "WHERE position IS NULL AND global_id NOT IN (SELECT global_id FROM global_history)");
    while (other.next()) cout << location(readLevel(other)) << '\n';
}

void levelInfo(const Database& db, const Level& level) {
    cout << '\n' << location(level) << '\n';
    if (level.rank) cout << "https://demonlist.org/classic/" << level.rank << '\n';
    auto q = db.query(R"(
        SELECT c.source,c.kind,c.nickname,c.video FROM achievements a
        JOIN confirmations c ON c.achievement_id=a.id WHERE a.gd_id=?)", level.gd);
    std::map<string, Id> counts;
    while (q.next()) {
        auto site = q.text(0);
        ++counts[site];
        if (site == "global" && q.text(1) == "verification")
            cout << "Global verifier — " << q.text(2) << "  ·  Video — " << q.text(3, Missing) << '\n';
    }
    auto summary = db.query("SELECT sum(progress=100),sum(progress<100) FROM results WHERE gd_id=?", level.gd);
    summary.next();
    cout << "Victors including verifiers — " << summary.number(0)
         << ". Players with partial progress — " << summary.number(1) << ".\nConfirmations —";
    bool first = true;
    for (const auto& [site, n] : counts) {
        cout << (first ? " " : "  ·  ") << source(site) << ' ' << n;
        first = false;
    }
    cout << '\n';
}

string grouped(Id value) {
    string out = to_string(value);
    for (size_t i = out.size(); i > 3; i -= 3) out.insert(i-3, ",");
    return out;
}

string pointsText(Id cents) {
    const auto fraction = cents % 100;
    return grouped(cents / 100) + (fraction < 10 ? ".0" : ".") + to_string(fraction);
}

struct PointStanding {
    Id player, cents, worldRank, countryRank;
    string nickname, region;
};

class PointsLeaderboard {
    const Database& db;
    vector<PointStanding> world;
    std::map<string, vector<size_t>> countries;
    std::unordered_map<Id, size_t> byPlayer;
    bool loaded = false;

    void load() {
        if (loaded) return;
        // Store hundredths as integers so equal totals always share a rank.
        auto q = db.query(R"(
            WITH level_scores AS MATERIALIZED (
                SELECT l.gd_id,CAST(round(CAST(json_extract(s.payload,'$.points') AS REAL)*100) AS INTEGER) AS cents
                FROM levels l JOIN source_levels s ON s.source='global' AND s.remote_id=CAST(l.global_id AS TEXT)
                WHERE l.position IS NOT NULL AND s.gd_id=l.gd_id
            ), completed AS (
                SELECT a.player_id,a.gd_id,l.cents
                FROM level_scores l CROSS JOIN achievements a ON a.gd_id=l.gd_id
                WHERE a.progress=100 AND l.cents>0
                GROUP BY a.gd_id,a.player_id
            ), scores AS (
                SELECT player_id,sum(cents) AS cents FROM completed GROUP BY player_id
            )
            SELECT p.id,p.nickname,p.country,s.cents
            FROM scores s JOIN players p ON p.id=s.player_id
            WHERE p.redirect_to IS NULL
            ORDER BY s.cents DESC,p.nickname COLLATE NOCASE,p.id)");
        while (q.next()) {
            PointStanding standing{q.number(0), q.number(3), static_cast<Id>(world.size()) + 1,
                                   0, q.text(1), q.text(2)};
            if (!world.empty() && world.back().cents == standing.cents)
                standing.worldRank = world.back().worldRank;
            if (!standing.region.empty()) {
                auto& local = countries[standing.region];
                standing.countryRank = static_cast<Id>(local.size()) + 1;
                if (!local.empty() && world[local.back()].cents == standing.cents)
                    standing.countryRank = world[local.back()].countryRank;
                local.push_back(world.size());
            }
            byPlayer.emplace(standing.player, world.size());
            world.push_back(std::move(standing));
        }
        loaded = true;
    }

public:
    explicit PointsLeaderboard(const Database& database) : db(database) {}

    void showPlayer(Id pid, const string& region) {
        load();
        auto score = byPlayer.find(pid);
        if (score == byPlayer.end()) {
            cout << "Completion points — 0.00  ·  World rank — Unranked  ·  Country rank — "
                 << (region.empty() ? Missing : "Unranked") << '\n';
            return;
        }
        const auto& row = world[score->second];
        cout << "Completion points — " << pointsText(row.cents) << "  ·  World rank — #"
             << grouped(row.worldRank) << " of " << grouped(world.size()) << "  ·  Country rank — ";
        if (row.countryRank)
            cout << '#' << grouped(row.countryRank) << " of " << grouped(countries.at(row.region).size());
        else cout << Missing;
        cout << '\n';
    }

    size_t count(const string& region) {
        load();
        if (region.empty()) return world.size();
        auto found = countries.find(region);
        return found != countries.end() ? found->second.size() : 0;
    }

    void show(const string& region, size_t start) {
        cout << "Completion points leaderboard — " << (region.empty() ? "Worldwide" : country(region)) << '\n';
        const auto size = count(region);
        if (!size) {
            cout << "No players with completion points.\n";
            return;
        }
        auto end = std::min(start + PageSize, size);
        for (size_t i = start; i < end; ++i) {
            const auto& row = world[region.empty() ? i : countries.at(region)[i]];
            cout << "  #" << std::setw(5) << grouped(region.empty() ? row.worldRank : row.countryRank)
                 << "  " << std::setw(12) << pointsText(row.cents)
                 << "  @" << row.player << "  " << row.nickname << "  ·  " << country(row.region) << '\n';
        }
        cout << "Rows " << grouped(start + 1) << "–" << grouped(end) << " of " << grouped(size)
             << ". Use 'next', 'prev', or @ID to open a profile.\n";
    }
};

void playerInfo(const Database& db, PointsLeaderboard& points, Id pid) {
    auto p = db.query("SELECT nickname,country,initial_country,profiles,possible_matches FROM players WHERE id=?", pid);
    if (!p.next()) throw std::runtime_error("Player not found.");
    cout << "\n@" << pid << "  " << p.text(0) << "  ·  Country — " << country(p.text(1))
         << "  ·  Initial country — " << country(p.text(2)) << '\n';
    auto r = db.query("SELECT count(*),sum(progress=100),sum(verified) FROM results WHERE player_id=?", pid);
    if (r.next() && r.number(0))
        cout << "Unique levels completed — " << r.number(1) << ", verifications — " << r.number(2)
             << ", levels in progress — " << r.number(0) - r.number(1) << ".\n";
    points.showPlayer(pid, p.text(1));
    auto n = db.count(R"(
        SELECT count(*) FROM conflicts c JOIN players a ON a.id=c.left_id JOIN players b ON b.id=c.right_id
        WHERE coalesce(a.redirect_to,a.id)=?1 OR coalesce(b.redirect_to,b.id)=?1)", pid);
    if (n) cout << "Matches to review — " << n << ". Type 'conflicts' to see them.\n";
    auto profiles = db.query(R"(
        SELECT json_extract(value,'$.source'),json_extract(value,'$.name'),json_extract(value,'$.country'),
               json_extract(value,'$.profile'),json_extract(value,'$.banned') FROM json_each(?))", p.text(3));
    while (profiles.next())
        cout << "  " << source(profiles.text(0)) << "  " << profiles.text(1) << "  "
             << profiles.text(2, "—") << "  " << profiles.text(3) << (profiles.number(4) ? "  [Banned]" : "") << '\n';
    auto possible = db.query("SELECT group_concat('@'||value,', ') FROM json_each(?)", p.text(4));
    if (possible.next() && !possible.text(0).empty()) cout << "Possible match — " << possible.text(0) << '\n';
}

string findCountryCode(const string& name) {
    const auto key = normalize(name);
    for (const auto& [code, label] : Countries) {
        if (key == normalize(code) || key == normalize(label)) return code;
    }
    // Some imported flags have an ISO code but no display name in the console.
    if (key.size() == 2 && key.find_first_not_of("abcdefghijklmnopqrstuvwxyz") == string::npos) {
        string code = key;
        for (auto& c : code) c = static_cast<char>(c - 'a' + 'A');
        return code;
    }
    return {};
}

// Called only by the hardest command, never when opening a level or profile.
void hardest(const Database& db, Level level, Id pid, const string& args) {
    const auto [modifier, requested] = split(args);
    if (!args.empty() && (modifier != "country" || (requested.empty() && !pid))) {
        cout << "Use 'hardest' or 'hardest country US'.\n";
        return;
    }
    string playerCountry;
    if (pid && !args.empty()) {
        auto q = db.query("SELECT country FROM players WHERE id=?", pid);
        if (q.next()) playerCountry = q.text(0);
    }
    const bool byCountry = !args.empty();
    const auto region = requested.empty() ? playerCountry : findCountryCode(requested);
    if (byCountry && region.empty()) {
        cout << (requested.empty() ? "This player has no known country. Enter a country code, e.g. 'hardest country US'.\n"
                                    : "Country not recognized. Try a country code, e.g. 'hardest country US'.\n");
        return;
    }
    if (pid) {
        auto q = db.query(R"(
            SELECT l.gd_id,l.name,l.position,l.pointer_position,l.global_id
            FROM achievements a JOIN levels l ON l.gd_id=a.gd_id
            WHERE a.player_id=? AND a.progress=100 AND l.position IS NOT NULL
            ORDER BY l.position,l.gd_id LIMIT 1)", pid);
        if (!q.next()) {
            cout << "Hardest level — no completed levels currently ranked on Global.\n";
            return;
        }
        level = readLevel(q);
        cout << "Hardest level on Global — #" << level.rank << ' ' << level.name << "  ·  GD ID " << level.gd << '\n';
    }
    if (!level.rank) {
        cout << "Hardest level comparison unavailable — this level has no current Global rank.\n";
        return;
    }
    const string population = byCountry ?
        R"(players p CROSS JOIN achievements a ON a.player_id=p.id
           JOIN levels l ON l.gd_id=a.gd_id
           WHERE p.country=?3 AND p.redirect_to IS NULL AND )" :
        R"(levels l CROSS JOIN achievements a ON a.gd_id=l.gd_id WHERE )";
    const auto sql = R"(
        WITH best AS (
            SELECT a.player_id,min(l.position) AS best_rank,max(l.gd_id=?1) AS has_level
            FROM )" + population + R"(l.position IS NOT NULL AND a.progress=100 GROUP BY a.player_id
        )
        SELECT count(*) FILTER (WHERE best_rank=?2 AND has_level),
               count(*) FILTER (WHERE best_rank>?2),count(*) FILTER (WHERE best_rank<?2),count(*)
        FROM best)";
    auto q = byCountry ? db.query(sql.c_str(), level.gd, level.rank, region) :
                         db.query(sql.c_str(), level.gd, level.rank);
    q.next();
    Id same = q.number(0), easier = q.number(1), harder = q.number(2), total = q.number(3);
    if (byCountry) {
        cout << "Country — " << country(region) << " (" << region << ")\n";
        if (!total) {
            cout << "No players in this country have a completed level currently ranked on Global.\n";
            return;
        }
    }
    const bool playerIncluded = pid && (!byCountry || playerCountry == region);
    if (pid) cout << "Other players with the same hardest level — " << grouped(same - playerIncluded) << '\n';
    else cout << "Players with this level as their hardest — " << grouped(same) << '\n';
    cout << "Players whose hardest level is easier — " << grouped(easier)
         << "\nPlayers whose hardest level is harder — " << grouped(harder) << '\n';
    if (same || pid) {
        Id rank = harder + 1;
        const bool projected = pid && !playerIncluded;
        if (projected) ++total;
        double percent = 100.0 * static_cast<double>(rank) / static_cast<double>(total);
        std::ostringstream top;
        if (percent >= 0.01) top << std::fixed;
        top << std::setprecision(2) << percent;
        cout << (projected ? "Projected rank by hardest level — #" : "Rank by hardest level — #")
             << grouped(rank) << " of " << grouped(total)
             << " players  ·  Top " << top.str() << "%\n";
    }
}

vector<Row> people(const Database& db, Id gd, const string& cmd, const string& arg) {
    const bool partial = cmd == "progress";
    std::set<Id> hits;
    if (cmd == "player")
        for (const auto& p : findPeople(db, arg, gd)) hits.insert(p.id);
    auto key = normalize(arg);
    auto q = db.query(R"(
        SELECT p.id,r.progress,r.verified,p.nickname,p.country
        FROM results r JOIN players p ON p.id=r.player_id WHERE r.gd_id=?
        ORDER BY r.progress DESC,r.verified DESC,p.nickname COLLATE NOCASE,p.id)", gd);
    vector<Row> rows;
    while (q.next()) {
        if ((q.number(1) < 100) != partial) continue;
        if (cmd == "player" && !hits.count(q.number(0))) continue;
        auto region = country(q.text(4));
        if (cmd == "country" && key != normalize(q.text(4)) && key != normalize(region)) continue;
        rows.push_back({q.number(0), gd, q.number(1), q.number(2) != 0,
                        "@" + q.text(0) + "  " + q.text(3) + "  ·  " + region, region});
    }
    return rows;
}

vector<Row> playerLevels(const Database& db, Id pid, const string& cmd) {
    auto q = db.query(R"(
        SELECT l.gd_id,l.name,l.position,l.pointer_position,l.global_id,r.progress,r.verified
        FROM results r JOIN levels l ON l.gd_id=r.gd_id WHERE r.player_id=?
        ORDER BY l.position IS NULL,l.position)", pid);
    vector<Row> rows;
    while (q.next()) {
        if (cmd == "progress" && q.number(5) == 100) continue;
        if (cmd == "completed" && q.number(5) < 100) continue;
        rows.push_back({pid, q.number(0), q.number(5), q.number(6) != 0, location(readLevel(q)), {}});
    }
    return rows;
}

void details(const Database& db, const Row& item, bool raw) {
    auto header = db.query(R"(
        SELECT l.gd_id,l.name,l.position,l.pointer_position,l.global_id,p.nickname
        FROM levels l,players p WHERE l.gd_id=? AND p.id=?)", item.gd, item.player);
    if (!header.next()) throw std::runtime_error("Record no longer available. Search again.");
    cout << "\n@" << item.player << "  " << header.text(5) << "  ·  " << location(readLevel(header)) << '\n';
    auto q = db.query(R"(
        SELECT a.id,c.source,c.nickname,c.progress,c.kind,c.deleted,c.video,c.achieved_at,c.raw,
               json_extract(j.value,'$.profile'),json_extract(j.value,'$.country'),json_extract(j.value,'$.banned')
        FROM achievements a JOIN confirmations c ON c.achievement_id=a.id
        JOIN players p ON p.id=a.player_id
        JOIN json_each(p.profiles) j ON json_extract(j.value,'$.origin')=c.origin_id
        WHERE a.player_id=? AND a.gd_id=? ORDER BY a.progress DESC,a.id,c.source)", item.player, item.gd);
    Id previous = 0;
    while (q.next()) {
        if (previous && previous != q.number(0)) cout << '\n';
        previous = q.number(0);
        cout << "    " << source(q.text(1)) << "  " << q.text(2) << "  " << q.number(3) << "%  "
             << q.text(4) << (q.number(11) ? "  [Banned]" : "") << (q.number(5) ? "  [Deleted]" : "")
             << "\n    Profile — " << q.text(9) << "  ·  Country — " << country(q.text(10))
             << "\n    Video — " << q.text(6, Missing) << '\n';
        if (!q.text(7).empty()) cout << "    Completion date — " << q.text(7) << '\n';
        if (raw) {
            if (sqlite3_libversion_number() >= 3046000) {
                auto json = db.query("SELECT json_pretty(?, '  ')", q.text(8));
                if (json.next()) cout << json.text(0) << '\n';
            } else cout << q.text(8) << '\n';
        }
    }
}

void page(const vector<Row>& rows, size_t start) {
    if (rows.empty()) {
        cout << "No matching records.\n";
        return;
    }
    auto end = std::min(start + PageSize, rows.size());
    for (size_t i = start; i < end; ++i) {
        const auto& r = rows[i];
        cout << std::setw(4) << i + 1 << ".  " << std::setw(3) << r.percent << "%  "
             << r.subject << (r.verification ? "  [Verification]" : "") << '\n';
    }
    cout << "Rows " << start+1 << "–" << end << " of " << rows.size()
         << ". Type '" << start+1 << "' for results and videos or 'data " << start+1
         << "' for the original JSON.\n";
}

void history(const Database& db, const Level& level, Id pid) {
    if (pid) {
        auto q = db.query("SELECT observed_at,event,previous,current FROM events "
                          "WHERE entity='player' AND identifier=? ORDER BY id DESC LIMIT 25", to_string(pid));
        while (q.next()) cout << q.text(0) << ' ' << q.text(1) << ' ' << q.text(2) << " → " << q.text(3) << '\n';
        return;
    }
    auto q = db.query("SELECT date,position FROM global_history WHERE global_id=? ORDER BY date", level.global);
    Id last = 0;
    while (q.next()) {
        if (last == q.number(1)) continue;
        last = q.number(1);
        cout << q.text(0).substr(0,10) << " #" << last << '\n';
    }
    auto events = db.query("SELECT observed_at,event,current FROM events "
                           "WHERE entity='level' AND identifier=? ORDER BY id", to_string(level.gd));
    while (events.next()) cout << events.text(0).substr(0,10) << ' ' << events.text(1) << ' ' << events.text(2) << '\n';
}

void links(const Database& db, Id pid) {
    auto q = db.query(R"(
        WITH names AS (
            SELECT json_extract(j.value,'$.origin') AS origin,json_extract(j.value,'$.name') AS name
            FROM players p, json_each(p.profiles) j WHERE p.id=?
        )
        SELECT a.name,b.name,l.video_key FROM links l
        JOIN names a ON a.origin=l.left_id JOIN names b ON b.origin=l.right_id
        WHERE l.video_key NOT IN (SELECT video_key FROM excluded_videos) ORDER BY l.video_key)", pid);
    while (q.next()) cout << q.text(0) << " ↔ " << q.text(1) << "  " << q.text(2) << '\n';
}

string conflictLabel(const Database& db, Id owner, Id origin) {
    auto q = db.query(R"(
        SELECT json_extract(j.value,'$.source'),json_extract(j.value,'$.name')
        FROM players p,json_each(p.profiles) j WHERE p.id=? AND json_extract(j.value,'$.origin')=?)", owner, origin);
    if (!q.next()) throw std::runtime_error("Missing source profile.");
    return "@" + to_string(owner) + " " + source(q.text(0)) + " " + q.text(1);
}

void conflicts(const Database& db, Id pid = 0) {
    auto q = db.query(R"(
        SELECT coalesce(a.redirect_to,a.id),coalesce(b.redirect_to,b.id),c.left_id,c.right_id,c.videos,
            (SELECT video_key FROM links WHERE left_id=c.left_id AND right_id=c.right_id
              AND video_key NOT IN (SELECT video_key FROM excluded_videos) LIMIT 1)
        FROM conflicts c JOIN players a ON a.id=c.left_id JOIN players b ON b.id=c.right_id
        ORDER BY c.videos DESC,c.left_id,c.right_id)");
    int found = 0;
    while (q.next()) {
        if (pid && pid != q.number(0) && pid != q.number(1)) continue;
        ++found;
        if (!pid && found > 25) continue;
        cout << conflictLabel(db,q.number(0),q.number(2)) << " ↔ " << conflictLabel(db,q.number(1),q.number(3))
             << "   ·  shared videos " << q.number(4) << "  ·  " << q.text(5) << '\n';
    }
    cout << "Conflicting matches — " << found << ". The profiles remain separate.\n";
    if (!pid && found > 25)
        cout << "Showing the first 25. Open a player with @ID to see all their conflicts.\n";
}

// A numeric pid selects a player card. Switching cards clears the current page.
Navigation card(const Database& db, PointsLeaderboard& points, const Level& level, Id pid = 0) {
    vector<Row> rows;
    size_t start = 0;
    auto info = [&] {
        if (pid) playerInfo(db, points, pid);
        else levelInfo(db, level);
    };
    info();
    cout << (pid ? PlayerMenu : LevelMenu) << '\n';
    for (;;) {
        auto [cmd, arg] = split(prompt(pid ? "@" + to_string(pid) : level.name));
        if (cmd.empty()) continue;
        if (quit(cmd)) return {Action::Exit, {}};
        if (cmd == "update" && arg == "partial") return {Action::PartialUpdate, {}};
        if (cmd == "update" && (arg.empty() || arg == "full")) return {Action::Update, {}};
        if (cmd == "level" || cmd == "search") return {Action::Search, arg};
        if (cmd == "back" || cmd == "0") return {};
        if (cmd == "info") info();
        else if (cmd == "hardest") hardest(db, level, pid, arg);
        else if (cmd == "history") history(db, level, pid);
        else if (pid && cmd == "links") links(db, pid);
        else if (pid && cmd == "conflicts") conflicts(db, pid);
        else if (!pid && cmd == "countries") {
            vector<string> names;
            for (const auto& r : people(db, level.gd, "victors", {})) names.push_back(r.region);
            showCountries(names);
        } else if (cmd == "next" || cmd == "prev" || cmd == "previous") {
            if (movePage(cmd, start, rows.size())) page(rows, start);
        } else if (digits(cmd) || cmd == "profile" || cmd == "data") {
            const auto& number = digits(cmd) ? cmd : arg;
            auto n = digits(number) && number.size() <= 9 ? std::stoul(number) : 0UL;
            if (rows.empty()) {
                cout << "Enter a row number after running " << (pid ? "'list'" : "'victors'")
                     << ". Try '1' or 'data 1'.\n";
                continue;
            }
            if (!n || n > rows.size()) {
                cout << "Enter a row number from 1 to " << rows.size() << ". Try '"
                     << (digits(cmd) ? "" : cmd + " ") << start+1 << "'.\n";
                continue;
            }
            if (cmd == "profile" && !pid) {
                pid = rows[n-1].player;
                rows.clear();
                start = 0;
                info();
                cout << PlayerMenu << '\n';
            } else details(db, rows[n-1], cmd == "data");
        } else if (cmd == "progress" || cmd == "list" || (pid && cmd == "completed") ||
                   (!pid && (cmd == "victors" || cmd == "player" || cmd == "country"))) {
            if ((cmd == "player" || cmd == "country") && arg.empty()) {
                cout << "Enter a player name or country after the command.\n";
                continue;
            }
            rows = pid ? playerLevels(db, pid, cmd) : people(db, level.gd, cmd, arg);
            start = 0;
            page(rows, start);
            if (rows.size() == 1) details(db, rows.front(), false);
        } else cout << (pid ? PlayerMenu : LevelMenu) << '\n';
    }
}
} // namespace

Action browse(const fs::path& path) {
    Database db(path);
    PointsLeaderboard points(db);
    optional<string> standingsRegion;
    size_t standingsStart = 0;
    cout << "Demonlist Tracker  ·  " << path.u8string() << '\n';
    stats(db);
    cout << HomeMenu << '\n';
    Navigation pending;
    while (pending.action == Action::Search) {
        if (pending.query.empty()) {
            auto text = prompt("Search");
            auto [cmd, arg] = split(text);
            auto key = fold(text);
            if (quit(key)) return Action::Exit;
            if (key == "update partial") return Action::PartialUpdate;
            if (key == "update" || key == "update full") return Action::Update;
            if (key.empty() || key == "help") cout << HomeMenu << '\n';
            else if (key == "stats") stats(db);
            else if (key == "archive") archive(db);
            else if (key == "conflicts") conflicts(db);
            else if (cmd == "top") {
                const auto [modifier, name] = split(arg);
                string region = name.empty() ? string{} : findCountryCode(name);
                if (!arg.empty() && (modifier != "country" || region.empty())) {
                    cout << "Use 'top' or 'top country US'.\n";
                    continue;
                }
                standingsRegion = std::move(region);
                standingsStart = 0;
                points.show(*standingsRegion, standingsStart);
            } else if (standingsRegion && (key == "next" || key == "prev" || key == "previous")) {
                if (movePage(key, standingsStart, points.count(*standingsRegion)))
                    points.show(*standingsRegion, standingsStart);
            } else if ((cmd == "player" && !arg.empty()) || text[0] == '@') {
                auto hits = findPeople(db, text[0] == '@' ? text : arg);
                if (hits.empty()) cout << "Player not found.\n";
                else if (hits.size() == 1) pending = card(db, points, {}, hits.front().id);
                else {
                    for (size_t i = 0; i < hits.size() && i < 30; ++i)
                        cout << '@' << hits[i].id << "  " << hits[i].nickname << "  ·  " << country(hits[i].region) << '\n';
                    cout << "Found " << hits.size() << " players. Refine the name or enter @ID.\n";
                }
            } else {
                pending.query = cmd == "level" || cmd == "search" ? arg : text;
                if (pending.query.empty()) cout << HomeMenu << '\n';
            }
            continue;
        }
        auto hits = findLevels(db, pending.query);
        pending.query.clear();
        if (hits.empty()) cout << NotFound;
        else if (hits.size() == 1) pending = card(db, points, hits.front());
        else {
            for (size_t i = 0; i < hits.size() && i < 30; ++i) cout << location(hits[i]) << '\n';
            cout << "Found " << hits.size() << " levels. Refine the name or enter 'id <GD ID>'.\n";
        }
    }
    return pending.action;
}
} // namespace tracker
