//! Tidekeeper: take a skiff through the lock and light the harbor beacon.
use bevy_app::{App, Update};
use bevy_ecs::prelude::*;

pub const TITLE: &str = "Tidekeeper";
pub const HZ: u32 = 60;
const LOCK: [i32; 2] = [72, 72];
const BEACON: [i32; 2] = [12, 132];

#[derive(Resource, Default)]
pub struct Round {
    skiff: [i32; 2],
    rudder: [i32; 2],
    open: bool,
    lit: bool,
}

pub struct Target {
    pub id: &'static str,
    pub label: &'static str,
    pub position: [i32; 2],
    pub in_range: bool,
}

impl Round {
    pub fn position(&self) -> [i32; 2] {
        self.skiff
    }

    pub fn objective(&self) -> &'static str {
        if self.lit {
            "Harbor safe"
        } else if self.open {
            "Light the beacon"
        } else {
            "Open the lock"
        }
    }

    pub fn targets(&self) -> impl Iterator<Item = Target> {
        let (id, label, position) = if self.open {
            ("beacon", "Harbor beacon", BEACON)
        } else {
            ("gate", "Lock gate", LOCK)
        };
        (!self.lit)
            .then_some(Target {
                id,
                label,
                position,
                in_range: self.skiff == position,
            })
            .into_iter()
    }

    pub fn interact(&mut self, id: &str) -> Result<&'static str, &'static str> {
        let target = self
            .targets()
            .find(|t| t.id == id)
            .ok_or("unknown_target")?;
        if !target.in_range {
            return Err("out_of_range");
        }
        if self.open {
            self.lit = true;
            Ok("lit")
        } else {
            self.open = true;
            Ok("opened")
        }
    }

    pub fn steer(&mut self, direction: [i32; 2]) {
        self.rudder = direction.map(i32::signum);
    }
}

pub fn step(mut round: ResMut<Round>) {
    let [dx, dy] = std::mem::take(&mut round.rudder);
    let north = if round.open { 144 } else { LOCK[1] };
    round.skiff[0] = (round.skiff[0] + dx).clamp(0, 144);
    round.skiff[1] = (round.skiff[1] + dy).clamp(0, north);
}

pub fn app() -> App {
    let mut app = App::new();
    app.init_resource::<Round>().add_systems(Update, step);
    app
}

#[test]
fn the_lock_blocks_passage_and_controls_last_one_step() {
    let mut app = app();
    let round = &mut *app.world_mut().resource_mut::<Round>();
    assert_eq!(round.interact("beacon"), Err("unknown_target"));
    assert_eq!(round.interact("gate"), Err("out_of_range"));
    for _ in 0..100 {
        app.world_mut().resource_mut::<Round>().steer([0, 1]);
        app.update();
    }
    app.world_mut().resource_mut::<Round>().steer([1, 0]);
    app.update();
    app.update();
    assert_eq!(app.world().resource::<Round>().position(), [1, LOCK[1]]);
}
