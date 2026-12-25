#include "common.hpp"

namespace tracker {
static void refresh(const fs::path& project, bool partial) {
    if (!fs::is_regular_file(project / "sync.cmd")) {
        std::cerr << "Update failed. Could not find sync.cmd in the project folder.\n";
        return;
    }
    wchar_t system[MAX_PATH];
    auto length = GetSystemDirectoryW(system, MAX_PATH);
    if (!length || length >= MAX_PATH) {
        std::cerr << "Update failed. Could not locate the Windows command interpreter.\n";
        return;
    }
    const auto shell = fs::path(system) / "cmd.exe";
    std::wstring command = L"cmd.exe /d /c .\\sync.cmd ";
    command += partial ? L"--partial" : L"--refresh";
    STARTUPINFOW startup{};
    startup.cb = sizeof(startup);
    PROCESS_INFORMATION process{};
    cout << (partial ? "Checking for new records.\n" :
             "Updating Global Demonlist, Pointercrate and AREDL. This may take a while.\n") << std::flush;
    if (!CreateProcessW(shell.c_str(), command.data(), nullptr, nullptr, TRUE, 0, nullptr,
                        project.c_str(), &startup, &process)) {
        auto error = GetLastError();
        std::cerr << "Could not start sync.cmd (Windows error " << error << ").\n";
        return;
    }
    CloseHandle(process.hThread);
    DWORD code = 1;
    bool finished = WaitForSingleObject(process.hProcess, INFINITE) == WAIT_OBJECT_0 &&
                    GetExitCodeProcess(process.hProcess, &code);
    CloseHandle(process.hProcess);
    if (finished && code == 0)
        cout << "Update complete. Reopening the database.\n";
    else
        std::cerr << (partial ? "Update incomplete. Run 'update partial' again to retry.\n" :
                      "Update incomplete. Run sync.cmd without arguments to resume.\n");
}
} // namespace tracker

int wmain(int argc, wchar_t** argv) {
    using namespace tracker;
    SetConsoleOutputCP(CP_UTF8);
    std::ios::sync_with_stdio(false);
    try {
        if (argc > 2 || (argc == 2 && (std::wstring(argv[1]) == L"--help" || std::wstring(argv[1]) == L"-h"))) {
            cout << "Usage: console.cmd [demonlist.sqlite3 | levels.json]\n"
                    "Search levels and players in a local SQLite database or Global Demonlist JSON export.\n"
                    "Type 'update' for a full download or 'update partial' to check for new records.\n";
            return argc > 2 ? 2 : 0;
        }
        wchar_t exe[32768];
        if (!GetModuleFileNameW(nullptr, exe, 32768)) throw std::runtime_error("Could not locate console.");
        auto root = fs::path(exe).parent_path().parent_path() / "data";
        auto db = root / "demonlist.sqlite3";
        auto json = root / "levels.json";
        fs::path selected = argc == 2 ? fs::absolute(argv[1]).lexically_normal() : fs::path{};
        for (;;) {
            auto file = selected.empty() ? (fs::is_regular_file(db) ? db : json) : selected;
            auto ext = fold(file.extension().u8string());
            bool sqlite = ext == ".sqlite3" || ext == ".sqlite" || ext == ".db";
            auto action = sqlite ? browse(file) : readGlobal(file, file == json);
            if (action != Action::Update && action != Action::PartialUpdate) return 0;
            if (file != db && file != json) {
                cout << "Updates apply only to project data. Start console.cmd without a file to update it.\n";
                continue;
            }
            // The reader has released its SQLite connection. Recheck available files after sync.
            refresh(root.parent_path(), action == Action::PartialUpdate);
            selected.clear();
        }
    } catch (const std::exception& e) {
        std::cerr << "Could not read the database — " << e.what() << '\n';
        return 1;
    }
}
