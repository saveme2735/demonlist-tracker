#pragma once

namespace tracker {
inline constexpr auto HomeMenu = R"menu(
  <name>          │  Find a level by name
  #<rank>         │  Open a level by its Global rank
  id <GD ID>      │  Open a level by its Geometry Dash ID
  player <name>   │  Find a player by name
  @<ID>           │  Open a player profile
  archive         │  Show levels removed from Global
  conflicts       │  Review conflicting player matches
  stats           │  Show database statistics
  help            │  Show available commands
  exit            │  Exit the program)menu";

inline constexpr auto LevelMenu = R"menu(
  hardest         │  Compare players' hardest levels with this one
  victors         │  List players who reached 100%
  progress        │  List players with progress below 100%
  player <name>   │  Find a victor by name on any site
  country <code>  │  Filter victors by country, e.g. country US
  countries       │  Show victor counts by country
  <row>           │  Show confirmations and links
  profile <row>   │  Open a player profile
  data <row>      │  Show raw confirmation data
  history         │  Show rank history
  info            │  Show level details
  next            │  Next page
  prev            │  Previous page
  level <query>   │  Open another level, e.g. 'level Acu'
  level           │  Return to search
  exit            │  Exit the program)menu";

inline constexpr auto PlayerMenu = R"menu(
  hardest         │  Compare your hardest level with other players
  list            │  List all levels for this player
  completed       │  List completed levels
  progress        │  List levels with progress below 100%
  <row>           │  Show confirmations and links
  data <row>      │  Show raw confirmation data
  links           │  Show videos shared across profiles
  conflicts       │  Review this player's conflicting matches
  history         │  Show profile history
  info            │  Show player details
  next            │  Next page
  prev            │  Previous page
  level <query>   │  Open another level, e.g. 'level Acu'
  level           │  Return to search
  exit            │  Exit the program)menu";

inline constexpr auto GlobalMenu = R"menu(Commands
  victors         │  List all completions
  player <name>   │  Find victors by part of a name
  countries       │  Show victor counts by country
  country <code>  │  Filter victors by country, e.g. country US
  progress        │  List records below 100%
  <row>           │  Show player profile and video
  info            │  Show level details
  help            │  Show available commands
  next            │  Next page
  prev            │  Previous page
  level <query>   │  Open another level, e.g. 'level Acu'
  level           │  Return to search
  exit            │  Exit the program)menu";
} // namespace tracker
