//! The game-specific seam. Map these calls to the library's existing player API.
use bevy_app::{App, Update};
use bevy_ecs::prelude::*;
use game::Round;
use playrelay_bevy::{Action, Effect, Game, Seat, Unload};
use serde_json::{Value, json};

pub struct Binding;

pub fn build() -> Option<App> {
    let mut app = game::app();
    app.world().get_resource::<Round>()?;
    app.add_systems(Update, (steer.before(game::step), settle.after(game::step)));
    Some(app)
}

impl Game for Binding {
    const NAME: &'static str = game::TITLE;
    const RATE: u32 = game::HZ;
    const KEYS: &'static [&'static str] = &["up", "down", "left", "right", "interact"];
    const ACTIONS: &'static [Action] = &[
        Action {
            name: "approach",
            mechanic: "navigation",
            version: 1,
            precondition: "Visible, reachable target",
        },
        Action {
            name: "interact",
            mechanic: "use",
            version: 1,
            precondition: "Visible target in reach and usable by this player",
        },
    ];

    fn observe(world: &World) -> Value {
        let round = world.resource::<Round>();
        let [x, y] = round.position();
        let entities: Vec<_> = round
            .targets()
            .map(|t| {
                let [x, y] = t.position;
                json!({"id":t.id, "label":t.label, "x":x, "y":y, "in_range":t.in_range})
            })
            .collect();
        json!({"self":{"x":x, "y":y}, "entities":entities, "objective":round.objective(), "ui":{}})
    }

    fn inspect(world: &World) -> Value {
        json!({"controller":"grid", "target_count":world.resource::<Round>().targets().count()})
    }

    fn act(world: &mut World, action: &str, target: Option<&str>) -> Result<Effect, &'static str> {
        let mut round = world.resource_mut::<Round>();
        let t = round
            .targets()
            .find(|t| Some(t.id) == target)
            .ok_or("unknown_target")?;
        match action {
            "approach" => Ok(Effect::Pursue(t.id.into())),
            "interact" if !t.in_range => Err("out_of_range"),
            "interact" => round.interact(t.id).map(Effect::Done),
            _ => Err("unknown_action"),
        }
    }
}

fn steer(seat: Res<Seat>, mut round: ResMut<Round>, mut commands: Commands) {
    let direction = if seat.goal().is_empty() {
        [
            i32::from(seat.held("right")) - i32::from(seat.held("left")),
            i32::from(seat.held("up")) - i32::from(seat.held("down")),
        ]
    } else if let Some(t) = round.targets().find(|t| t.id == seat.goal()) {
        let [x, y] = round.position();
        let [tx, ty] = t.position;
        if t.in_range {
            [0, 0]
        } else if x != tx {
            [tx.saturating_sub(x).signum(), 0]
        } else {
            [0, ty.saturating_sub(y).signum()]
        }
    } else {
        // Never steer to a remembered coordinate or report a phantom arrival.
        commands.trigger(Unload);
        [0, 0]
    };
    round.steer(direction);
}

fn settle(mut seat: ResMut<Seat>, mut round: ResMut<Round>) {
    if seat.held("interact") {
        let nearby = round.targets().find(|t| t.in_range);
        if let Some(t) = nearby
            && let Ok(event) = round.interact(t.id)
        {
            seat.event(event);
        }
    } else if round.targets().any(|t| t.id == seat.goal() && t.in_range) {
        seat.arrive();
    }
}
