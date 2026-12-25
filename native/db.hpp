#pragma once
#include <windows.h>
#ifdef BUNDLED_SQLITE
#include <sqlite3.h>
#else
#include <winsqlite/winsqlite3.h>
#endif
#include <filesystem>
#include <memory>
#include <stdexcept>
#include <string>

namespace tracker {
using std::string;
using Id = sqlite3_int64;
namespace fs = std::filesystem;

// Each query owns its statement. No statement may outlive its database.
class Query {
    std::unique_ptr<sqlite3_stmt, decltype(&sqlite3_finalize)> stmt{nullptr, sqlite3_finalize};

    void check(int rc) const {
        if (rc != SQLITE_OK)
            throw std::runtime_error(sqlite3_errmsg(sqlite3_db_handle(stmt.get())));
    }
    void bind(int i, Id n) { check(sqlite3_bind_int64(stmt.get(), i, n)); }
    void bind(int i, const string& s) {
        check(sqlite3_bind_text(stmt.get(), i, s.data(), static_cast<int>(s.size()), SQLITE_TRANSIENT));
    }

public:
    template<class... Args>
    Query(sqlite3* db, const char* sql, const Args&... args) {
        sqlite3_stmt* raw = nullptr;
        int rc = sqlite3_prepare_v2(db, sql, -1, &raw, nullptr);
        stmt.reset(raw);
        if (rc != SQLITE_OK) throw std::runtime_error(sqlite3_errmsg(db));
        if (sqlite3_bind_parameter_count(raw) != sizeof...(args))
            throw std::logic_error("Wrong number of SQL parameters");
        [[maybe_unused]] int i = 0;
        (bind(++i, args), ...);
    }
    bool next() {
        int rc = sqlite3_step(stmt.get());
        if (rc == SQLITE_DONE) return false;
        if (rc != SQLITE_ROW) check(rc);
        return true;
    }
    Id number(int i) const { return sqlite3_column_int64(stmt.get(), i); }
    string text(int i, const string& fallback = {}) const {
        auto s = sqlite3_column_text(stmt.get(), i);
        if (!s || !*s) return fallback;
        return string(reinterpret_cast<const char*>(s), sqlite3_column_bytes(stmt.get(), i));
    }
};

class Database {
    std::unique_ptr<sqlite3, decltype(&sqlite3_close_v2)> handle{nullptr, sqlite3_close_v2};

    Database(const string& name, int flags) {
        sqlite3* raw = nullptr;
        int rc = sqlite3_open_v2(name.c_str(), &raw, flags, nullptr);
        handle.reset(raw);
        if (rc != SQLITE_OK)
            throw std::runtime_error(name + " — " + (raw ? sqlite3_errmsg(raw) : "SQLite failed to open"));
        sqlite3_busy_timeout(raw, 10000);
    }
public:
    explicit Database(const fs::path& path) : Database(path.u8string(), SQLITE_OPEN_READONLY) {}
    // The JSON reader uses an isolated in-memory connection for SQLite JSON functions.
    Database() : Database(":memory:", SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE) {}

    template<class... Args>
    Query query(const char* sql, const Args&... args) const {
        return Query(handle.get(), sql, args...);
    }
    template<class... Args>
    Id count(const char* sql, const Args&... args) const {
        auto q = query(sql, args...);
        return q.next() ? q.number(0) : 0;
    }
};
} // namespace tracker
