#include "common.hpp"

int wmain(int argc, wchar_t** argv) {
    using namespace tracker;
    SetConsoleOutputCP(CP_UTF8);
    std::ios::sync_with_stdio(false);
    try {
        if (argc > 2 || (argc == 2 && (std::wstring(argv[1]) == L"--help" || std::wstring(argv[1]) == L"-h"))) {
            cout << "Usage: console.cmd [demonlist.sqlite3 | levels.json]\n"
                    "Search levels and players in a local SQLite database or Global Demonlist JSON export.\n";
            return argc > 2 ? 2 : 0;
        }
        wchar_t exe[32768];
        if (!GetModuleFileNameW(nullptr, exe, 32768)) throw std::runtime_error("Could not locate console.");
        auto root = fs::path(exe).parent_path().parent_path() / "data";
        auto db = root / "demonlist.sqlite3";
        auto json = root / "levels.json";
        fs::path file = argc == 2 ? fs::absolute(argv[1]).lexically_normal() : (fs::exists(db) ? db : json);
        auto ext = fold(file.extension().u8string());
        if (ext == ".sqlite3" || ext == ".sqlite" || ext == ".db") browse(file);
        else readGlobal(file, file == json);
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "Could not read the database — " << e.what() << '\n';
        return 1;
    }
}
