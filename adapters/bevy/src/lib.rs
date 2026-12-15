//! Development-only PlayRelay v1 client for Bevy 0.20.1.
#![cfg(feature = "development")]
#![forbid(unsafe_code)]

#[cfg(not(debug_assertions))]
compile_error!("PlayRelay requires debug assertions; remove the development feature for shipping");

mod operations;
mod wire;

use bevy_app::{App, Plugin, PostUpdate, PreUpdate};
use bevy_ecs::prelude::*;
use serde_json::{Value, json};
use std::{collections::VecDeque, path::PathBuf, time::Instant};
use wire::{Link, Request};

/// Game-owned action descriptions. Only player actions can be registered.
pub struct Action {
    pub name: &'static str,
    pub mechanic: &'static str,
    pub version: u32,
    pub precondition: &'static str,
}

/// Start a persistent goal, or report a synchronous game event.
pub enum Effect {
    Pursue(String),
    Done(&'static str),
}

/// Hooks run on the game thread in PreUpdate, with Seat scoped out of World.
/// Return only visible state from observe; reject invalid actions before mutation.
pub trait Game: 'static {
    const NAME: &'static str;
    const RATE: u32;
    const KEYS: &'static [&'static str];
    const ACTIONS: &'static [Action];
    fn observe(world: &World) -> Value;
    fn inspect(world: &World) -> Value;
    fn act(world: &mut World, action: &str, target: Option<&str>) -> Result<Effect, &'static str>;
}

/// Add once to the app. No tickets or sockets are needed in gameplay systems.
pub fn relay<G: Game>(path: PathBuf) -> impl Plugin {
    move |app: &mut App| {
        install::<G>(app, Link::spawn(path.clone()));
    }
}

fn install<G: Game>(app: &mut App, link: Link) {
    app.insert_resource(Seat::new(Some(link)))
        .add_observer(|_: On<Interrupt>, mut seat: ResMut<Seat>| {
            seat.handoff(true);
        })
        .add_observer(|_: On<Unload>, mut seat: ResMut<Seat>| seat.detach(false))
        .add_systems(PreUpdate, serve::<G>)
        .add_systems(PostUpdate, notify);
}

/// Trigger before reading controls to give the local player priority.
#[derive(Event)]
pub struct Interrupt;

/// Trigger before removing the mechanic or leaving the level.
#[derive(Event)]
pub struct Unload;

#[derive(Resource)]
pub struct Seat {
    link: Option<Link>,
    failed: bool,
    tick: u64,
    lease: String,
    human: bool,
    keys: Vec<String>,
    deadline: Instant,
    goal: String,
    seq: u64,
    notified: u64,
    events: VecDeque<Value>,
}

fn lease() -> String {
    let mut bytes = [0u8; 16];
    getrandom::fill(&mut bytes).expect("OS randomness unavailable");
    format!("{:032x}", u128::from_le_bytes(bytes))
}

impl Seat {
    fn new(link: Option<Link>) -> Self {
        Self {
            link,
            failed: false,
            tick: 0,
            lease: lease(),
            human: false,
            keys: Vec::new(),
            deadline: Instant::now(),
            goal: String::new(),
            seq: 0,
            notified: 0,
            events: VecDeque::new(),
        }
    }

    pub fn stopped(&self) -> bool {
        self.link.is_none()
    }
    pub fn failed(&self) -> bool {
        self.failed
    }

    pub fn held(&self, key: &str) -> bool {
        self.keys.iter().any(|k| k == key)
    }

    pub fn goal(&self) -> &str {
        &self.goal
    }

    pub fn event(&mut self, kind: &str) {
        self.seq += 1;
        if self.events.len() == 128 {
            self.events.pop_front();
        }
        self.events
            .push_back(json!({"kind":kind,"tick":self.tick,"seq":self.seq}));
    }

    pub fn arrive(&mut self) {
        if !self.goal.is_empty() {
            self.goal.clear();
            self.event("arrived");
        }
    }

    fn detach(&mut self, failed: bool) {
        self.cancel();
        self.keys.clear();
        self.lease.clear();
        self.link = None;
        self.failed = failed;
    }

    fn cancel(&mut self) {
        if !self.goal.is_empty() {
            self.goal.clear();
            self.event("cancelled");
        }
    }

    fn expire(&mut self, now: Instant) {
        if !self.keys.is_empty() && now >= self.deadline {
            self.keys.clear();
            self.event("input_expired");
        }
    }

    fn driver(&self) -> &'static str {
        if self.human { "human" } else { "agent" }
    }

    fn handoff(&mut self, human: bool) -> Value {
        self.cancel();
        self.keys.clear();
        self.human = human;
        self.lease = lease();
        self.event(if human { "takeover" } else { "released" });
        let mut reply = json!({"driver": self.driver(), "tick": self.tick, "seq": self.seq});
        if human {
            reply["lease"] = json!(self.lease);
        }
        reply
    }
}

fn serve<G: Game>(world: &mut World) {
    world.resource_scope(|world, mut seat: Mut<Seat>| {
        let Some(link) = seat.link.take() else {
            return;
        };
        let status = link.closed.try_recv();
        if !matches!(status, Err(crossbeam_channel::TryRecvError::Empty)) {
            seat.detach(!matches!(status, Ok(Ok(()))));
            return;
        }
        seat.tick += 1;
        for request in link.requests.try_iter().take(32) {
            let mut reply = json!({"v":1,"id":request.id});
            match seat.call::<G>(world, &request) {
                Ok(result) => reply["result"] = result,
                Err(code) => reply["error"] = json!({"code":code}),
            }
            if link.replies.try_send(reply).is_err() {
                seat.detach(true);
                return;
            }
        }
        seat.expire(Instant::now());
        seat.link = Some(link);
    });
}

fn notify(mut seat: ResMut<Seat>) {
    let Some(link) = seat.link.as_ref() else {
        return;
    };
    if seat.seq != seat.notified {
        if link
            .replies
            .try_send(json!({"v":1,"seq":seat.seq}))
            .is_err()
        {
            seat.detach(true);
        } else {
            seat.notified = seat.seq;
        }
    }
}

#[cfg(test)]
mod tests;
