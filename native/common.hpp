#pragma once
#include "db.hpp"
#include "menus.hpp"
#include <algorithm>
#include <iomanip>
#include <iostream>
#include <map>
#include <optional>
#include <sstream>
#include <utility>
#include <vector>

namespace tracker {
using std::cout;
using std::vector;
using std::to_string;
using std::optional;
using std::nullopt;

constexpr size_t PageSize = 15;
constexpr auto Missing = "Unavailable";
constexpr auto NotFound = "Level not found. Try part of the name.\n";
struct Level {
    Id gd;
    string name;
    Id rank;
    Id pointer;
    Id global;
};

enum class Action { Search, Update, PartialUpdate, Exit };

struct Navigation {
    Action action = Action::Search;
    string query;
};

string trim(const string& s);
string fold(const string& s);
string normalize(string s);
string prompt(const string& label);
std::pair<string, string> split(const string& input);
bool digits(const string& s);
bool quit(const string& command);
bool movePage(const string& command, size_t& start, size_t count);
string country(const string& code);
string source(const string& site);
string location(const Level& level);
void showCountries(const vector<string>& values);
Action browse(const fs::path& path);
Action readGlobal(const fs::path& path, bool allowProgress);
} // namespace tracker
