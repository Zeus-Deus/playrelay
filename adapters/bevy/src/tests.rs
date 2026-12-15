use super::*;
use crossbeam_channel::{Receiver, Sender, bounded};
use std::time::Duration;

// A game with no legal actions: these are adapter checks, not game rules.
struct Empty;
impl Game for Empty {
    const NAME: &'static str = "test";
    const RATE: u32 = 60;
    const KEYS: &'static [&'static str] = &["right"];
    const ACTIONS: &'static [Action] = &[];
    fn observe(_: &World) -> Value {
        json!({"self":{},"objective":"test","entities":[],"ui":{},"lease":"untrusted","debug":true})
    }
    fn inspect(_: &World) -> Value {
        json!({"debug":true})
    }
    fn act(_: &mut World, _: &str, _: Option<&str>) -> Result<Effect, &'static str> {
        unreachable!()
    }
}

fn request(seat: &mut Seat, role: &str, op: &str, args: Value) -> Result<Value, &'static str> {
    let r = serde_json::from_value(json!({"v":1,"id":1,"role":role,"op":op,"args":args})).unwrap();
    seat.call::<Empty>(&mut World::new(), &r)
}

#[test]
fn handoff_revokes_every_previous_lease_even_on_repeat_takeover() {
    let mut seat = Seat::new(None);
    let first = seat.lease.clone();
    let take = |seat: &mut Seat| request(seat, "human", "takeover", json!({}));
    let taken = take(&mut seat);
    assert!(taken.is_ok(), "takeover: {taken:?}");
    let taken = taken.unwrap();
    assert_eq!(taken["driver"], "human");
    let again = take(&mut seat).unwrap();
    assert_ne!(again["lease"], taken["lease"]);
    assert_eq!(
        request(
            &mut seat,
            "human",
            "release",
            json!({"lease":taken["lease"]})
        ),
        Err("stale_lease")
    );
    let back = request(
        &mut seat,
        "human",
        "release",
        json!({"lease":again["lease"]}),
    )
    .unwrap();
    assert_eq!(back["driver"], "agent");
    assert!(back.get("lease").is_none());
    assert_ne!(first, seat.lease);
    assert_eq!(
        request(&mut seat, "player", "cancel", json!({"lease":first})),
        Err("stale_lease")
    );
}

#[test]
fn human_input_requires_the_current_lease_and_supported_keys() {
    let mut seat = Seat::new(None);
    let token = request(&mut seat, "human", "takeover", json!({})).unwrap()["lease"].clone();
    let send = |s: &mut Seat, role: &str, lease: Value, keys: Value| {
        request(s, role, "input", json!({"lease":lease,"keys":keys}))
    };
    assert_eq!(
        send(&mut seat, "human", json!("bad"), json!([])),
        Err("stale_lease")
    );
    assert_eq!(
        send(&mut seat, "player", token.clone(), json!([])),
        Err("forbidden")
    );
    assert_eq!(
        send(&mut seat, "human", token.clone(), json!(["menu"])),
        Err("invalid_arguments")
    );
    assert_eq!(
        send(&mut seat, "human", token.clone(), json!(["right", "right"])),
        Err("invalid_arguments")
    );
    let reply = send(&mut seat, "human", token.clone(), json!(["right"])).unwrap();
    assert!(reply["tick"].is_u64() && reply["seq"].is_u64());
    send(&mut seat, "human", token, json!([])).unwrap();
}

struct Session {
    app: App,
    output: Receiver<Value>,
    close: Sender<std::io::Result<()>>,
}

fn session() -> Session {
    let mut app = App::new();
    let (_, requests) = bounded(1);
    let (replies, output) = bounded(4);
    let (close, closed) = bounded(1);
    install::<Empty>(
        &mut app,
        Link {
            requests,
            replies,
            closed,
        },
    );
    Session { app, output, close }
}

#[test]
fn one_notification_per_changed_tick_even_with_multiple_events() {
    let Session {
        mut app,
        output,
        close,
    } = session();
    app.update();
    assert!(output.is_empty());
    app.world_mut().resource_mut::<Seat>().event("one");
    app.world_mut().resource_mut::<Seat>().event("two");
    app.update();
    assert_eq!(output.try_recv(), Ok(json!({"v":1,"seq":2})));
    app.update();
    assert!(output.is_empty());
    app.world_mut().resource_mut::<Seat>().event("three");
    app.update();
    assert_eq!(output.try_recv(), Ok(json!({"v":1,"seq":3})));
    close.send(Ok(())).unwrap();
    app.update();
    assert!(app.world().resource::<Seat>().stopped());
}

#[test]
fn detach_while_driving_releases_controls_before_gameplay() {
    #[derive(Resource, Default)]
    struct Distance(i32);
    for agent in [true, false] {
        let Session {
            mut app,
            close,
            output: _output,
        } = session();
        app.init_resource::<Distance>().add_systems(
            bevy_app::Update,
            |seat: Res<Seat>, mut x: ResMut<Distance>| {
                if seat.goal() == "gate" || seat.held("right") {
                    x.0 += 1;
                }
            },
        );
        let mut seat = app.world_mut().resource_mut::<Seat>();
        if agent {
            seat.goal = "gate".into();
        } else {
            let human = seat.handoff(true);
            request(
                &mut seat,
                "human",
                "input",
                json!({"lease":human["lease"],"keys":["right"]}),
            )
            .unwrap();
        }
        app.update();
        assert_eq!(app.world().resource::<Distance>().0, 1);
        close.send(Ok(())).unwrap();
        app.update();
        assert_eq!(
            app.world().resource::<Distance>().0,
            1,
            "continued after detach"
        );
        let seat = app.world().resource::<Seat>();
        assert!(seat.stopped() && !seat.failed());
        assert!(seat.goal().is_empty() && !seat.held("right"));
    }
}

#[test]
fn unload_cancels_the_goal_and_drops_the_connection() {
    let mut run = session();
    let world = run.app.world_mut();
    world.resource_mut::<Seat>().goal = "gate".into();
    world.trigger(Unload);
    let seat = world.resource::<Seat>();
    assert!(seat.stopped() && seat.goal().is_empty());
    assert!(
        run.output
            .recv_timeout(Duration::ZERO)
            .unwrap_err()
            .is_disconnected()
    );
}

#[test]
fn local_interrupt_revokes_held_remote_keys() {
    let mut run = session();
    let world = run.app.world_mut();
    let mut seat = world.resource_mut::<Seat>();
    let human = seat.handoff(true);
    let args = json!({"lease":human["lease"],"keys":["right"]});
    request(&mut seat, "human", "input", args.clone()).unwrap();
    assert!(seat.held("right"));
    world.trigger(Interrupt);
    let mut seat = world.resource_mut::<Seat>();
    assert!(!seat.held("right"));
    assert_eq!(
        request(&mut seat, "human", "input", args),
        Err("stale_lease")
    );
}

#[test]
fn no_game_supplied_lease_or_diagnostics_in_observations() {
    let mut seat = Seat::new(None);
    for role in ["human", "spectator", "inspector", "player"] {
        let view = request(&mut seat, role, "observe", json!({})).unwrap();
        assert_eq!(view.get("lease").is_some(), role == "player");
        assert!(view.get("debug").is_none());
        if role != "inspector" {
            assert_eq!(
                request(&mut seat, role, "inspect", json!({})),
                Err("forbidden")
            );
        }
        if role != "player" {
            let args = json!({"lease":seat.lease,"action":"approach"});
            assert_eq!(request(&mut seat, role, "act", args), Err("forbidden"));
        }
    }
    assert_eq!(
        request(&mut seat, "developer", "inspect", json!({})),
        Err("forbidden")
    );
    assert_eq!(
        request(&mut seat, "player", "takeover", json!({})),
        Err("forbidden")
    );
}

#[test]
fn ring_signals_loss_only_when_events_after_the_cursor_are_missing() {
    let mut seat = Seat::new(None);
    for _ in 0..130 {
        seat.event("stop");
    }
    for (after, lost, count) in [
        (0, true, 128),
        (2, false, 128),
        (129, false, 1),
        (130, false, 0),
    ] {
        let page = request(&mut seat, "spectator", "events", json!({"after":after})).unwrap();
        assert_eq!(page["lost"], lost);
        assert_eq!(page["seq"], 130);
        assert_eq!(page["events"].as_array().unwrap().len(), count);
    }
}

#[test]
fn expired_input_never_moves_the_cart_after_a_stalled_frame() {
    let mut seat = Seat::new(None);
    let token = seat.handoff(true);
    let mut input: Request =
        serde_json::from_value(json!({"v":1,"id":1,"role":"human","op":"input",
        "args":{"keys":["right"], "lease":token["lease"]}}))
        .unwrap();
    let mut world = World::new();
    seat.call::<Empty>(&mut world, &input).unwrap();
    input.received += Duration::from_millis(250);
    seat.call::<Empty>(&mut world, &input).unwrap();
    seat.expire(input.received + Duration::from_millis(399));
    assert!(seat.held("right"));
    seat.expire(input.received + Duration::from_millis(400));
    assert!(!seat.held("right"));
    assert_eq!(seat.events.back().unwrap()["kind"], "input_expired");
}
