#pragma once

namespace tracker {
inline constexpr auto HomeMenu = R"menu(
  <name>          │  Find a level by name
  #<rank>         │  Open a level by its Global rank
  id <GD ID>      │  Open a level by its Geometry Dash ID
  player <name>   │  Find a player by name
  @<ID>           │  Open a player profile
  top             │  Rank players worldwide by completion points
  top country US  │  Rank players by points in one country
  archive         │  Show levels removed from Global
  conflicts       │  Review conflicting player matches
  stats           │  Show database statistics
  update          │  Download fresh data from all three lists
  update partial  │  Download new records using saved pages
  help            │  Show available commands
  exit            │  Exit the program)menu";

inline constexpr auto LevelMenu = R"menu(
  hardest         │  Compare players' hardest levels with this one
  hardest country │  Compare within a country, e.g. hardest country US
  victors         │  List players who reached 100%
  progress        │  List players with progress below 100%
  player <name>   │  Find a victor by name on any site
  country <code>  │  Filter victors by country, e.g. country US
  countries       │  Show victor counts by country
  history         │  Show rank history
  info            │  Show level details

  After 'victors' or 'progress', replace 1 with the number on the left.
  1               │  Show results by site and videos for the player on line 1
  profile 1       │  Open the profile of the player on line 1
  data 1          │  Also show the sites' JSON records for the player on line 1

  next            │  Next page
  prev            │  Previous page
  level Acu       │  Open another level by name, rank or GD ID
  back            │  Return to the main search
  update          │  Download fresh data from all three lists
  update partial  │  Download new records using saved pages
  exit            │  Exit the program)menu";

inline constexpr auto PlayerMenu = R"menu(
  hardest         │  Compare your hardest level with other players
  hardest country │  Compare within the player's country, or use hardest country US
  list            │  List all levels for this player
  completed       │  List completed levels
  progress        │  List levels with progress below 100%
  links           │  Show videos shared across profiles
  conflicts       │  Review this player's conflicting matches
  history         │  Show profile history
  info            │  Show player details

  After 'list', 'completed' or 'progress', replace 1 with the number on the left.
  1               │  Show results by site and videos for the level on line 1
  data 1          │  Also show the sites' JSON records for the level on line 1

  next            │  Next page
  prev            │  Previous page
  level Acu       │  Open another level by name, rank or GD ID
  back            │  Return to the main search
  update          │  Download fresh data from all three lists
  update partial  │  Download new records using saved pages
  exit            │  Exit the program)menu";

inline constexpr auto GlobalMenu = R"menu(Commands
  victors         │  List all completions
  player <name>   │  Find victors by part of a name
  countries       │  Show victor counts by country
  country <code>  │  Filter victors by country, e.g. country US
  progress        │  List records below 100%
  1               │  After 'victors' or 'progress', show links for line 1
  info            │  Show level details
  help            │  Show available commands
  next            │  Next page
  prev            │  Previous page
  level Acu       │  Open another level by name or rank
  back            │  Return to the main search
  update          │  Download fresh data from all three lists
  update partial  │  Download new records using saved pages
  exit            │  Exit the program)menu";
} // namespace tracker
