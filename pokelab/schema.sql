PRAGMA foreign_keys = ON;
CREATE TABLE species (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, type TEXT NOT NULL
);
CREATE TABLE moves (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
    power INTEGER NOT NULL CHECK (power >= 0)
);
CREATE TABLE captures (
    id INTEGER PRIMARY KEY,
    nickname TEXT NOT NULL CHECK (length(nickname) BETWEEN 1 AND 60),
    level INTEGER NOT NULL CHECK (level BETWEEN 1 AND 100),
    region TEXT NOT NULL CHECK (region IN ('Kanto','Johto','Hoenn','Sinnoh')),
    shiny INTEGER NOT NULL CHECK (shiny IN (0,1)),
    favorite INTEGER NOT NULL CHECK (favorite IN (0,1)),
    reviewed INTEGER NOT NULL CHECK (reviewed IN (0,1)),
    species_id INTEGER NOT NULL REFERENCES species(id)
);
CREATE TABLE capture_moves (
    capture_id INTEGER NOT NULL REFERENCES captures(id) ON DELETE CASCADE,
    move_id INTEGER NOT NULL REFERENCES moves(id),
    PRIMARY KEY (capture_id, move_id)
);
