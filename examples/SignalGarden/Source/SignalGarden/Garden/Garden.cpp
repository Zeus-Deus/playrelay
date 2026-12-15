#include "Garden.h"

namespace Garden {

static bool valid(int i)
{
    return i >= 0 && i < TargetCount;
}

const char* id(int i)
{
    constexpr const char* names[] = {"aurora", "solstice", "vesper", "gate"};
    return valid(i) ? names[i] : "";
}

const char* label(int i)
{
    constexpr const char* names[] = {"Aurora", "Solstice", "Vesper", "Departure Gate"};
    return valid(i) ? names[i] : "";
}

static Result event(const char* kind = nullptr, int target = NoTarget)
{
    return {true, kind, target};
}

static Result refused(const char* kind, int target = NoTarget)
{
    return {false, kind, target};
}

static void clearInput(World& w)
{
    w.keys = 0;
    w.goal = NoTarget;
    w.waypoint = {0, 0};
}

static void layout(World& w)
{
    clearInput(w);
    w.powered = 0;
    w.open = false;
    w.menu = false;
    w.pos = {800, 480};
    const Point sites[] = {{200, 250}, {200, 710}, {1150, 200}};
    for (int i = 0; i < Gate; ++i)
        w.targets[i] = sites[(w.config.seed % Gate + i) % Gate];
    w.targets[Gate] = {1410, 480};
    w.planters[0] = {400, 200, 540, 410};
    w.planters[1] = {400, 550, 540, 760};
    w.planters[2] = {1100, 380, 1180, 580};
    w.count = 3;
    if (w.round >= 2) {
        w.planters[w.count++] = {730, 300, 870, 360};
        w.planters[w.count++] = {730, 600, 870, 660};
    }
    if (w.round >= 3) {
        w.planters[w.count++] = {615, 370, 655, 590};
        w.planters[w.count++] = {955, 370, 995, 590};
    }
}

Result start(World& w, Config config)
{
    if (config.reach < 48 || config.reach > 140 || config.arrival < 48 || config.arrival > 140)
        return refused("invalid_config");
    w.config = config;
    w.tick = 0;
    w.round = 1;
    w.score = 0;
    layout(w);
    return event("round_started");
}

static int squaredDistance(Point a, Point b)
{
    const int x = a.x - b.x, y = a.y - b.y;
    return x * x + y * y;
}

int nearest(const World& w)
{
    int best = 0;
    for (int i = 1; i < TargetCount; ++i)
        if (squaredDistance(w.pos, w.targets[i]) < squaredDistance(w.pos, w.targets[best]))
            best = i;
    return best;
}

bool inReach(const World& w, int i)
{
    return valid(i) && squaredDistance(w.pos, w.targets[i]) <= w.config.reach * w.config.reach;
}

Result canInteract(const World& w, int i)
{
    if (!valid(i)) return refused("invalid_target");
    if (w.menu) return refused("menu_open", i);
    if (!inReach(w, i)) return refused("out_of_reach", i);
    if (i == Gate && w.powered != (1 << Gate) - 1) return refused("beacons_required", i);
    if (w.powered & (1 << i)) return refused("already_active", i);
    return event();
}

Result interact(World& w, int i)
{
    const Result ready = canInteract(w, i);
    if (!ready.ok) return ready;
    w.goal = NoTarget;
    w.waypoint = {0, 0};
    if (i == Gate) {
        if (w.open) {
            if (w.round == Rounds) return restart(w);
            ++w.round;
            layout(w);
            return event("round_started");
        }
        w.open = true;
        w.score += 300 * w.round;
        return event("gate_opened", i);
    }
    w.powered |= 1 << i;
    w.score += 100 * w.round;
    return event("activated", i);
}

Result restart(World& w)
{
    if (w.menu) return refused("menu_open");
    w.round = 1;
    w.score = 0;
    layout(w);
    return event("restarted");
}

Result input(World& w, int keys)
{
    const int pressed = keys & ~w.keys;
    clearInput(w);
    w.keys = keys & (Map | Use | Restart);
    if (pressed & Map) {
        w.menu = !w.menu;
        return event(w.menu ? "map_opened" : "map_closed");
    }
    if (w.menu)
        return (keys & (Up | Down | Left | Right)) || (pressed & (Use | Restart))
            ? refused("menu_open") : event();
    const int buttons = w.keys;
    if (pressed & Restart) {
        const Result result = restart(w);
        w.keys = buttons;
        return result;
    }
    w.keys = keys;
    if (pressed & Use) {
        const Result result = interact(w, nearest(w));
        w.keys |= buttons;
        return result;
    }
    return event();
}

Result cancel(World& w)
{
    const bool active = w.keys || w.goal != NoTarget;
    clearInput(w);
    return event(active ? "cancelled" : nullptr);
}

static Rect expanded(Rect r)
{
    return {r.left - Radius, r.top - Radius, r.right + Radius, r.bottom + Radius};
}

// Axis-aligned sweeps. Touching an expanded edge is legal, crossing it is not.
static bool clearSegment(const World& w, Point a, Point b)
{
    if (b.x < Bounds.left + Radius || b.x > Bounds.right - Radius ||
        b.y < Bounds.top + Radius || b.y > Bounds.bottom - Radius)
        return false;
    for (int i = 0; i < w.count; ++i) {
        const Rect r = expanded(w.planters[i]);
        if ((a.x <= r.left && b.x <= r.left) || (a.x >= r.right && b.x >= r.right) ||
            (a.y <= r.top && b.y <= r.top) || (a.y >= r.bottom && b.y >= r.bottom))
            continue;
        return false;
    }
    return true;
}

static void walk(World& w, int dx, int dy)
{
    while (dx || dy) {
        const Point next{w.pos.x + dx, w.pos.y + dy};
        if (clearSegment(w, w.pos, next)) {
            w.pos = next;
            return;
        }
        dx += (dx < 0) - (dx > 0);
        dy += (dy < 0) - (dy > 0);
    }
}

static int taxi(Point a, Point b)
{
    const int dx = a.x - b.x, dy = a.y - b.y;
    return (dx < 0 ? -dx : dx) + (dy < 0 ? -dy : dy);
}

static bool connect(const World& w, Point a, Point b, Point& bend)
{
    bend = {b.x, a.y};
    if (clearSegment(w, a, bend) && clearSegment(w, bend, b)) return true;
    bend = {a.x, b.y};
    return clearSegment(w, a, bend) && clearSegment(w, bend, b);
}

// Dijkstra over expanded planter corners with straight or L-shaped links.
// Keep just the first turn in the world; each turn strictly reduces the cost.
static bool nextTurn(const World& w, Point end, Point& turn)
{
    struct Node {
        Point pos, first;
        int cost;
        bool done;
    };
    Node nodes[2 + 4 * MaxPlanters];
    nodes[0].pos = w.pos;
    nodes[1].pos = end;
    int count = 2;
    for (int i = 0; i < w.count; ++i) {
        const Rect r = expanded(w.planters[i]);
        nodes[count++].pos = {r.left, r.top};
        nodes[count++].pos = {r.right, r.top};
        nodes[count++].pos = {r.left, r.bottom};
        nodes[count++].pos = {r.right, r.bottom};
    }
    constexpr int infinity = 1000000;
    for (int i = 0; i < count; ++i) {
        nodes[i].cost = infinity;
        nodes[i].done = false;
    }
    nodes[0].cost = 0;
    for (;;) {
        int best = -1;
        for (int i = 0; i < count; ++i) {
            if (!nodes[i].done && nodes[i].cost < (best < 0 ? infinity : nodes[best].cost))
                best = i;
        }
        if (best < 0) return false;
        const Node& from = nodes[best];
        if (best == 1) {
            turn = from.first;
            return true;
        }
        nodes[best].done = true;
        for (int i = 1; i < count; ++i) {
            Node& to = nodes[i];
            const int cost = from.cost + taxi(from.pos, to.pos);
            Point bend;
            if (to.done || cost >= to.cost || !connect(w, from.pos, to.pos, bend)) continue;
            to.cost = cost;
            to.first = best == 0 ? (taxi(from.pos, bend) ? bend : to.pos) : from.first;
        }
    }
}

Result approach(World& w, int i)
{
    if (!valid(i)) return refused("invalid_target");
    if (w.menu) return refused("menu_open", i);
    Point turn;
    if (!nextTurn(w, w.targets[i], turn)) return refused("unreachable", i);
    clearInput(w);
    w.goal = i;
    w.waypoint = turn;
    return event("approaching", i);
}

static int stride(int delta)
{
    return delta < -5 ? -5 : delta > 5 ? 5 : delta;
}

static Result follow(World& w)
{
    const int i = w.goal;
    const Point target = w.targets[i];
    const int limit = w.config.arrival * w.config.arrival;
    if (squaredDistance(w.pos, target) > limit) {
        if (!taxi(w.pos, w.waypoint) && !nextTurn(w, target, w.waypoint)) {
            clearInput(w);
            return refused("unreachable", i);
        }
        walk(w, stride(w.waypoint.x - w.pos.x), stride(w.waypoint.y - w.pos.y));
        if (squaredDistance(w.pos, target) > limit) return event();
    }
    clearInput(w);
    return event("arrived", i);
}

Result step(World& w)
{
    ++w.tick;
    if (w.goal != NoTarget) return follow(w);
    const int dx = !!(w.keys & Right) - !!(w.keys & Left);
    const int dy = !!(w.keys & Down) - !!(w.keys & Up);
    const int speed = dx && dy ? 3 + int(w.tick % 2) : 5;
    walk(w, dx * speed, 0);
    walk(w, 0, dy * speed);
    return event();
}

uint64_t digest(const World& w)
{
    // FNV-1a over little-endian 32-bit words. Never hash padding or unused slots.
    uint64_t hash = 14695981039346656037ull;
    auto word = [&](uint32_t value) {
        for (int i = 0; i < 4; ++i) {
            hash ^= value & 255;
            hash *= 1099511628211ull;
            value >>= 8;
        }
    };
    auto point = [&](Point p) { word(p.x); word(p.y); };
    word(uint32_t(w.tick));
    word(uint32_t(w.tick >> 32));
    word(w.config.seed);
    word(w.config.reach);
    word(w.config.arrival);
    point(w.pos);
    for (Point p : w.targets) point(p);
    word(w.count);
    for (int i = 0; i < w.count; ++i) {
        const Rect& r = w.planters[i];
        word(r.left);
        word(r.top);
        word(r.right);
        word(r.bottom);
    }
    word(w.round);
    word(w.score);
    word(w.powered);
    word(w.open);
    word(w.menu);
    word(w.keys);
    word(w.goal);
    point(w.waypoint);
    return hash;
}

} // namespace Garden
