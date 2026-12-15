#include "Garden/Garden.h"

// A narrow scalar ABI: don't make the renderer depend on C++ struct layout.
static Garden::World world{};

#define EXPOSE(name) __attribute__((export_name(#name)))

EXPOSE(start) void begin() { Garden::start(world); }
EXPOSE(step) const char* advance() { return Garden::step(world).kind; }
EXPOSE(approach) const char* route(int i) { return Garden::approach(world, i).kind; }
EXPOSE(interact) const char* use(int i) { return Garden::interact(world, i).kind; }
EXPOSE(cancel) void cancel() { Garden::cancel(world); }
EXPOSE(input) const char* input(int mask) { return Garden::input(world, mask).kind; }
EXPOSE(keys) int keys() { return world.keys; }
EXPOSE(menu) int menu() { return world.menu; }
EXPOSE(nearest) int nearest() { return Garden::nearest(world); }
EXPOSE(ready) int ready(int i) { return Garden::canInteract(world, i).ok; }

EXPOSE(tick) uint32_t tick() { return uint32_t(world.tick); }
EXPOSE(round) int level() { return world.round; }
EXPOSE(score) int score() { return world.score; }
EXPOSE(goal) int goal() { return world.goal; }
EXPOSE(open) int gateOpen() { return world.open; }
EXPOSE(powered) int powered() { return world.powered; }
EXPOSE(inReach) int nearTarget(int i) { return Garden::inReach(world, i); }
EXPOSE(x) int x() { return world.pos.x; }
EXPOSE(y) int y() { return world.pos.y; }
EXPOSE(gate) int gate() { return Garden::Gate; }
EXPOSE(rounds) int rounds() { return Garden::Rounds; }
EXPOSE(label) const char* title(int i) { return Garden::label(i); }

static Garden::Point site(int i)
{
    return i >= 0 && i < Garden::TargetCount ? world.targets[i] : Garden::Point{};
}

EXPOSE(targetX) int targetX(int i) { return site(i).x; }
EXPOSE(targetY) int targetY(int i) { return site(i).y; }
EXPOSE(count) int count() { return world.count; }

static Garden::Rect bounds(int i)
{
    return i >= 0 && i < world.count ? world.planters[i] : Garden::Bounds;
}

EXPOSE(left) int left(int i) { return bounds(i).left; }
EXPOSE(right) int right(int i) { return bounds(i).right; }
EXPOSE(top) int top(int i) { return bounds(i).top; }
EXPOSE(bottom) int bottom(int i) { return bounds(i).bottom; }
