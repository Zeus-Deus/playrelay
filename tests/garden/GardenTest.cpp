#include "../../examples/SignalGarden/Source/SignalGarden/Garden/Garden.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <type_traits>

using namespace Garden;

void check(bool value, const char* message)
{
    if (!value) {
        std::fprintf(stderr, "%s\n", message);
        std::exit(1);
    }
}

bool same(Point a, Point b)
{
    return a.x == b.x && a.y == b.y;
}

void initialGarden()
{
    static_assert(std::is_trivially_copyable_v<World> && sizeof(World) <= 256);
    World w{};
    check(start(w).ok && w.round == 1 && w.tick == 0, "start in round one");
    check(!w.open && !w.menu && !w.powered && !w.score && !w.keys && w.goal == NoTarget,
          "start clear of progress and held input");
    check(w.config.reach == 84 && w.config.arrival == 72, "default distances");
    check(same(w.pos, {800, 480}) && w.count >= 3, "central hub and planters");
    const char* ids[] = {"aurora", "solstice", "vesper", "gate"};
    for (int i = 0; i < TargetCount; ++i) {
        check(std::strcmp(id(i), ids[i]) == 0 && *label(i), "stable target identity");
        check(!same(w.pos, w.targets[i]), "start away from target");
    }
    check(!*id(-1) && !*label(TargetCount), "unknown targets have no name");
    World other{};
    check(start(other, {2, 48, 140}).ok && other.config.seed == 2 &&
          !same(w.targets[0], other.targets[0]), "seeded configuration");
    check(!start(other, {0, 47, 72}).ok && !start(other, {0, 48, 141}).ok &&
          other.config.seed == 2, "out of range start must not reset world");
}

bool clear(const World& w)
{
    const Point p = w.pos;
    if (p.x < Bounds.left + Radius || p.x > Bounds.right - Radius ||
        p.y < Bounds.top + Radius || p.y > Bounds.bottom - Radius)
        return false;
    for (int i = 0; i < w.count; ++i) {
        const Rect r = w.planters[i];
        if (p.x + Radius > r.left && p.x - Radius < r.right &&
            p.y + Radius > r.top && p.y - Radius < r.bottom)
            return false;
    }
    return true;
}

void advance(World& w, int ticks)
{
    for (int i = 0; i < ticks; ++i) {
        const auto result = step(w);
        check(result.ok && !result.kind && clear(w), "quiet tick must stay on the path");
    }
}

void footwork()
{
    World w{};
    start(w);
    input(w, Right);
    advance(w, 60);
    check(w.tick == 60 && w.pos.x == w.planters[2].left - Radius, "stop at planter edge");
    input(w, Right | Up);
    advance(w, 10);
    check(w.pos.y < 480 && w.pos.x == w.planters[2].left - Radius, "slide along wall");
    input(w, Down | Left | Up | Right);
    const Point still = w.pos;
    advance(w, 4);
    check(same(still, w.pos), "opposites cancel");
    input(w, Down);
    advance(w, 200);
    check(w.pos.y == Bounds.bottom - Radius, "stop at floor edge");
    input(w, Left);
    advance(w, 1);
    check(w.pos.x == still.x - 5, "move at 300 units per second");
    const Point last = w.pos;
    check(cancel(w).ok && !w.keys, "release manual controls");
    advance(w, 60);
    check(same(last, w.pos), "handoff without rollback or drift");
}

void expect(Result result, bool ok, const char* kind, int target = NoTarget)
{
    check(result.ok == ok && result.kind && std::strcmp(result.kind, kind) == 0 &&
          result.target == target, kind);
}

void beaconOnFoot()
{
    World w{};
    start(w);
    expect(interact(w, -1), false, "invalid_target");
    expect(interact(w, TargetCount), false, "invalid_target");
    expect(interact(w, Gate), false, "out_of_reach", Gate);
    expect(input(w, Use), false, "out_of_reach", nearest(w));
    input(w, Left);
    advance(w, 120);
    input(w, Up);
    advance(w, 29);
    const int i = nearest(w);
    check(!inReach(w, i) && w.targets[i].y == 250, "one unit outside reach");
    expect(canInteract(w, i), false, "out_of_reach", i);
    advance(w, 1);
    check(inReach(w, i) && canInteract(w, i).ok && !w.powered, "valid preview only");
    World branch = w;
    expect(input(w, Use), true, "activated", i);
    check(w.powered == (1 << i) && w.score == 100, "award exactly one beacon");
    check(!branch.powered && !branch.score, "independent copies");
    expect(interact(branch, i), true, "activated", i);
    check(branch.powered == w.powered && branch.score == w.score, "same interaction rules");
    check(!input(w, Use).kind, "holding use does not repeat");
    input(w, 0);
    expect(input(w, Use), false, "already_active", i);
    check(w.score == 100, "no double credit");
}

void arrive(World& w, int i)
{
    expect(approach(w, i), true, "approaching", i);
    check(w.goal == i && !w.keys, "goal replaces held input");
    for (int n = 0; n < 800; ++n) {
        const Point before = w.pos;
        const Result result = step(w);
        const int distance = std::abs(w.pos.x - before.x) + std::abs(w.pos.y - before.y);
        check(clear(w) && distance <= 5, "agent must walk with clearance");
        if (result.kind) {
            expect(result, true, "arrived", i);
            check(w.goal == NoTarget && nearest(w) == i, "arrival releases navigation");
            const Point stop = w.pos;
            advance(w, 60);
            check(same(stop, w.pos), "no drift, timeout, or repeated arrival");
            return;
        }
        check(distance > 0 && result.ok, "continuous progress to target");
    }
    check(false, "navigation exceeded tick budget");
}

void gateDetour()
{
    World w{};
    start(w);
    input(w, Left);
    expect(approach(w, Gate), true, "approaching", Gate);
    expect(approach(w, TargetCount), false, "invalid_target");
    check(w.goal == Gate && !w.keys, "bad request must not hijack goal");
    advance(w, 75);
    check(w.pos.y != 480, "detour around central planter");
    const Point stop = w.pos;
    expect(cancel(w), true, "cancelled");
    advance(w, 90);
    check(same(stop, w.pos) && w.goal == NoTarget, "cancel mid-route with no momentum");
    arrive(w, Gate);
    check(inReach(w, Gate), "default approach ends in reach");
    const Point arrived = w.pos;
    arrive(w, Gate);
    check(same(arrived, w.pos), "already arrived stays still");
    expect(canInteract(w, Gate), false, "beacons_required", Gate);
    expect(interact(w, Gate), false, "beacons_required", Gate);
    check(!w.open && !w.score && !w.powered, "locked gate denied without progress");
    approach(w, 0);
    input(w, Left);
    check(w.goal == NoTarget, "manual input supersedes navigation");
}

void modalMap()
{
    World w{};
    start(w);
    approach(w, Gate);
    advance(w, 25);
    const Point saved = w.pos;
    expect(input(w, Map | Right | Use), true, "map_opened");
    check(w.menu && w.goal == NoTarget && !(w.keys & Right), "modal drops movement");
    check(!input(w, Map).kind && w.menu, "holding M cannot close map");
    expect(approach(w, 0), false, "menu_open", 0);
    expect(canInteract(w, Gate), false, "menu_open", Gate);
    expect(interact(w, Gate), false, "menu_open", Gate);
    expect(restart(w), false, "menu_open");
    expect(input(w, Restart | Use | Left), false, "menu_open");
    advance(w, 60);
    check(w.menu && same(w.pos, saved), "modal intercepts buttons and movement");
    cancel(w);
    check(w.menu, "handoff cannot dismiss map");
    expect(input(w, Map | Left | Use), true, "map_closed");
    advance(w, 60);
    check(!w.menu && !w.powered && same(saved, w.pos), "closing map replays nothing");
    arrive(w, 1);
    input(w, Map);
    input(w, 0);
    expect(input(w, Use), false, "menu_open");
    expect(interact(w, 1), false, "menu_open", 1);
    input(w, Map | Use);
    check(!input(w, Use).kind && !w.powered, "button held through close must re-arm");
}

void campaign()
{
    World w{};
    start(w, {42, 48, 48});
    for (int cycle = 0; cycle != 2; ++cycle) {
        int score = 0, count = 0;
        for (int round = 1; round <= Rounds; ++round) {
            check(w.round == round && w.count > count && w.count <= MaxPlanters &&
                  !w.open && !w.powered && w.score == score && clear(w), "escalating course");
            count = w.count;
            for (int i = 0; i < Gate; ++i) {
                arrive(w, i);
                expect(interact(w, i), true, "activated", i);
                score += round * 100;
                check(w.score == score, "round value");
                arrive(w, Gate);
                if (i < Gate - 1) expect(interact(w, Gate), false, "beacons_required", Gate);
            }
            expect(input(w, Use), true, "gate_opened", Gate);
            score += round * 300;
            check(w.open && w.score == score && !input(w, Use).kind, "gate stays open");
            advance(w, 120);
            input(w, 0);
            const auto tick = w.tick;
            expect(input(w, Use), true, round == Rounds ? "restarted" : "round_started");
            check(w.tick == tick && !input(w, Use).kind, "advance preserves time and edge");
        }
        check(w.round == 1 && !w.score && w.config.seed == 42, "repeat campaign");
    }
    arrive(w, 0);
    approach(w, Gate);
    expect(interact(w, 0), true, "activated", 0);
    check(w.goal == NoTarget, "successful interaction stops old goal");
    approach(w, Gate);
    const auto tick = w.tick;
    expect(input(w, Restart | Right), true, "restarted");
    check(w.goal == NoTarget && !w.score && !w.powered && w.tick == tick &&
          w.config.reach == 48 && same(w.pos, {800, 480}), "restart preserves config only");
    advance(w, 2);
    check(!input(w, Restart).kind && same(w.pos, {800, 480}), "no held restart repeat");
    expect(restart(w), true, "restarted");
}

void journal()
{
    World a{}, b{};
    start(a);
    start(b);
    approach(a, Gate);
    approach(b, Gate);
    for (int i = 0; i < 50; ++i) {
        step(a);
        step(b);
        check(digest(a) == digest(b), "identical commands and steps");
    }
    auto different = [&](World changed) {
        check(digest(a) != digest(changed), "digest must cover every authoritative field");
    };
    b = a; b.tick += uint64_t{1} << 32; different(b);
    b = a; b.config.seed++; different(b);
    b = a; b.config.arrival++; different(b);
    b = a; b.config.reach++; different(b);
    b = a; b.pos.y++; different(b);
    b = a; b.targets[Gate].x++; different(b);
    b = a; b.planters[2].bottom--; different(b);
    b = a; b.count--; different(b);
    b = a; b.round++; different(b);
    b = a; b.score++; different(b);
    b = a; b.powered++; different(b);
    b = a; b.open = true; different(b);
    b = a; b.menu = true; different(b);
    b = a; b.keys = Use; different(b);
    b = a; b.goal = 1; different(b);
    b = a; b.waypoint.x++; different(b);
    b = a; b.planters[MaxPlanters - 1].top++;
    check(digest(a) == digest(b), "unused capacity is not state");
    b = a;
    cancel(b);
    different(b);
    input(b, Left);
    advance(b, 5);
    b = a;
    for (int i = 0; i < 180; ++i) {
        step(a);
        step(b);
        check(digest(a) == digest(b), "restore a moving branch and replay to arrival");
    }
}

void routesAndTuning()
{
    World w{};
    for (uint32_t seed = 0; seed < 3; ++seed) {
        start(w, {seed});
        for (int round = 1; round <= Rounds; ++round) {
            for (int from = 0; from < TargetCount; ++from) {
                World origin = w;
                arrive(origin, from);
                for (int to = 0; to < TargetCount; ++to) {
                    World branch = origin;
                    arrive(branch, to);
                    check(inReach(branch, to), "default approach from any site ends in reach");
                }
                arrive(w, from);
                check(interact(w, from).ok, "play whole course at default distances");
            }
            check(interact(w, Gate).ok, "enter next course");
        }
    }
    start(w, {0, 48, 140});
    arrive(w, Gate);
    expect(interact(w, Gate), false, "out_of_reach", Gate);
    w.config.arrival = 48;
    arrive(w, Gate);
    expect(interact(w, Gate), false, "beacons_required", Gate);
    w.planters[0] = {350, Bounds.top, 450, Bounds.bottom};
    const auto before = digest(w);
    expect(approach(w, 0), false, "unreachable", 0);
    check(digest(w) == before, "failed route admission is atomic");
}

int main()
{
    initialGarden();
    footwork();
    beaconOnFoot();
    gateDetour();
    modalMap();
    campaign();
    journal();
    routesAndTuning();
}
