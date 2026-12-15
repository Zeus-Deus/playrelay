use bevy_app::{App, AppExit, Last, ScheduleRunnerPlugin, Update};
use bevy_ecs::prelude::*;
use playrelay_bevy::{Action, Effect, Game, Seat, relay};
use serde_json::{Value, json};
use std::time::Duration;

#[derive(Component, Default)]
struct Cart {
    x: i32,
    drive: i32,
}

#[derive(Component, Default)]
struct Gate {
    open: bool,
}

impl Gate {
    fn deliver(&mut self, x: i32) -> Result<(), &'static str> {
        if !near_gate(x) {
            return Err("out_of_range");
        }
        if self.open {
            return Err("already_open");
        }
        self.open = true;
        Ok(())
    }
}

const GATE_X: i32 = 150;

const REACH: i32 = 4;

fn near_gate(x: i32) -> bool {
    (x - GATE_X).abs() <= REACH
}

fn steer(seat: Res<Seat>, mut cart: Single<&mut Cart>) {
    cart.drive = if seat.goal() == "gate" && !near_gate(cart.x) {
        (GATE_X - cart.x).signum()
    } else {
        i32::from(seat.held("right")) - i32::from(seat.held("left"))
    };
}

fn dock(mut seat: ResMut<Seat>, mut cart: Single<&mut Cart>, mut gate: Single<&mut Gate>) {
    if seat.held("interact") && gate.deliver(cart.x).is_ok() {
        seat.event("opened");
    }
    if seat.goal() == "gate" && near_gate(cart.x) {
        cart.drive = 0;
        seat.arrive();
    }
}

fn install_track(app: &mut App) {
    app.add_systems(Update, roll);
}

fn roll(mut cart: Single<&mut Cart>, gate: Single<&Gate>) {
    let stop = if gate.open { 180 } else { GATE_X };
    cart.x = (cart.x + cart.drive).clamp(-30, stop);
}

#[derive(Resource)]
struct Course {
    cart: Entity,
    gate: Entity,
    stops: [Entity; 2],
}

#[derive(Component)]
struct Stop {
    id: &'static str,
    label: &'static str,
    x: i32,
    visible: bool,
}

fn spawn_course(app: &mut App) {
    let cart = app.world_mut().spawn(Cart::default()).id();
    let gate = app
        .world_mut()
        .spawn((
            Gate::default(),
            Stop {
                id: "gate",
                label: "Parcel gate",
                x: GATE_X,
                visible: true,
            },
        ))
        .id();
    let siding = app
        .world_mut()
        .spawn(Stop {
            id: "hidden",
            label: "Service siding",
            x: -20,
            visible: false,
        })
        .id();
    app.insert_resource(Course {
        cart,
        gate,
        stops: [gate, siding],
    });
}

impl Game for Course {
    const NAME: &'static str = "Switchyard Courier";
    const RATE: u32 = 60;

    const KEYS: &'static [&'static str] = &["left", "right", "interact"];
    const ACTIONS: &'static [Action] = &[
        Action {
            name: "approach",
            mechanic: "rail",
            version: 1,
            precondition: "visible stop",
        },
        Action {
            name: "interact",
            mechanic: "delivery",
            version: 1,
            precondition: "closed gate within reach",
        },
    ];

    fn act(world: &mut World, action: &str, target: Option<&str>) -> Result<Effect, &'static str> {
        let course = world.resource::<Course>();
        let stop = world.get::<Stop>(course.gate).unwrap();
        if !stop.visible || target != Some(stop.id) {
            return Err("unknown_target");
        }
        match action {
            "approach" => Ok(Effect::Pursue("gate".into())),
            "interact" => {
                let x = world.get::<Cart>(course.cart).unwrap().x;
                let mut gate = world.get_mut::<Gate>(course.gate).unwrap();
                gate.deliver(x)?;
                Ok(Effect::Done("opened"))
            }
            _ => Err("unknown_action"),
        }
    }

    fn inspect(world: &World) -> Value {
        let course = world.resource::<Course>();
        let cart = world.get::<Cart>(course.cart).unwrap();
        let gate = world.get::<Gate>(course.gate).unwrap();
        json!({"delivered":gate.open,"drive":cart.drive})
    }

    fn observe(world: &World) -> Value {
        let course = world.resource::<Course>();
        let cart = world.get::<Cart>(course.cart).unwrap();
        let gate = world.get::<Gate>(course.gate).unwrap();
        let entities: Vec<_> = course.stops.iter().filter_map(|&e| world.get::<Stop>(e))
            .filter(|stop| stop.visible)
            .map(|s| json!({"id":s.id,"label":s.label,"x":s.x,"y":0,"in_range":(cart.x-s.x).abs() <= REACH})).collect();
        json!({
            "self":{"x":cart.x,"y":0},
            "objective":if gate.open {"Open"} else {"Deliver the parcel to the gate"},
            "entities":entities,
            "ui":{"menu":false}
        })
    }
}

fn exit_on_detach(seat: Res<Seat>, cart: Single<&Cart>, mut exits: MessageWriter<AppExit>) {
    if seat.stopped() {
        exits.write(if seat.failed() || cart.drive != 0 {
            AppExit::error()
        } else {
            AppExit::Success
        });
    }
}

fn main() -> AppExit {
    let Some(ticket) = std::env::args_os().nth(1) else {
        eprintln!("usage: courier PATH/adapter.json");
        return AppExit::error();
    };
    let mut app = App::new();
    spawn_course(&mut app);
    install_track(&mut app);
    app.add_plugins(ScheduleRunnerPlugin::run_loop(Duration::from_secs_f64(
        1.0 / Course::RATE as f64,
    )))
    .add_plugins(relay::<Course>(ticket.into()))
    .add_systems(Update, (steer.before(roll), dock.after(roll)))
    .add_systems(Last, exit_on_detach)
    .run()
}

#[test]
fn cart_hits_both_stops_and_cannot_cross_the_closed_gate() {
    let mut app = App::new();
    let cart = app.world_mut().spawn(Cart::default()).id();
    let gate = app.world_mut().spawn(Gate::default()).id();
    install_track(&mut app);
    for (direction, expected) in [(1, 150), (-1, -30)] {
        app.world_mut().get_mut::<Cart>(cart).unwrap().drive = direction;
        for _ in 0..200 {
            app.update();
        }
        assert_eq!(app.world().get::<Cart>(cart).unwrap().x, expected);
    }
    app.world_mut().get_mut::<Gate>(gate).unwrap().open = true;
    app.world_mut().get_mut::<Cart>(cart).unwrap().drive = 1;
    for _ in 0..300 {
        app.update();
    }
    assert_eq!(app.world().get::<Cart>(cart).unwrap().x, 180);
}

#[test]
fn invisible_stops_are_neither_observable_nor_valid_targets() {
    let mut app = App::new();
    spawn_course(&mut app);
    let world = app.world_mut();
    let course = world.resource::<Course>();
    let gate = course.gate;
    assert_eq!(course.stops.len(), 2);
    let entities = &Course::observe(world)["entities"];
    assert_eq!(entities.as_array().unwrap().len(), 1);
    assert_eq!(entities[0]["id"], "gate");
    world.get_mut::<Stop>(gate).unwrap().visible = false;
    assert_eq!(Course::observe(world)["entities"], json!([]));
    for id in ["hidden", "gate"] {
        assert!(matches!(
            Course::act(world, "approach", Some(id)),
            Err("unknown_target")
        ));
    }
}
