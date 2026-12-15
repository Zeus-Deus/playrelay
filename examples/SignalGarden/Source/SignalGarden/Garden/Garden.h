#pragma once

#include <stdint.h>

namespace Garden {

struct Point { int x, y; };
struct Rect { int left, top, right, bottom; };

constexpr int Width = 1600, Height = 900;
constexpr Rect Bounds{64, 132, 1536, 828};
constexpr int Radius = 20, BeaconRadius = 32, GateRadius = 44;
constexpr int NoTarget = -1, Gate = 3, TargetCount = 4;
constexpr int Rounds = 3, MaxPlanters = 7;

enum Key : int {
    Up = 1, Down = 2, Left = 4, Right = 8, Use = 16, Map = 32, Restart = 64
};

struct Config {
    uint32_t seed = 1;
    int reach = 84;
    int arrival = 72;
};

struct World {
    uint64_t tick;
    Config config;
    Point pos, targets[TargetCount];
    Rect planters[MaxPlanters];
    int count, round, score, powered;
    bool open, menu;
    int keys, goal;
    Point waypoint;
};

struct Result {
    bool ok;
    const char* kind; // null for quiet success
    int target;
};

const char* id(int target);
const char* label(int target);
int nearest(const World& world);
bool inReach(const World& world, int target);
Result canInteract(const World& world, int target);
uint64_t digest(const World& world);

Result start(World& world, Config config = {});
Result restart(World& world);
Result approach(World& world, int target);
Result interact(World& world, int target);
Result input(World& world, int keys); // replace held keys; buttons fire on rising edges
Result cancel(World& world);
Result step(World& world); // one 60 Hz tick

} // namespace Garden
