//! v1 dispatch. The authenticated broker supplies roles and validates argument schemas.
use super::{Effect, Game, Request, Seat};
use bevy_ecs::world::World;
use serde_json::{Value, json};
use std::time::Duration;

type Reply = Result<Value, &'static str>;

fn describe<G: Game>() -> Value {
    let actions: Vec<_> = G::ACTIONS
        .iter()
        .map(|a| {
            json!({
                "name": a.name, "mechanic": a.mechanic, "version": a.version,
                "permission": "player", "precondition": a.precondition
            })
        })
        .collect();
    json!({
        "game": G::NAME, "engine": "Bevy 0.20.1", "rate": G::RATE,
        "adapter_release": "0.6.0",
        "actions": actions, "keys": G::KEYS,
        "capabilities": ["observe", "events", "wait", "act", "cancel", "takeover", "input", "release", "inspect"]
    })
}

impl Seat {
    pub(super) fn call<G: Game>(&mut self, world: &mut World, request: &Request) -> Reply {
        let role = request.role.as_str();
        if !matches!(role, "player" | "human" | "spectator" | "inspector") {
            return Err("forbidden");
        }
        match request.op.as_str() {
            "describe" => Ok(describe::<G>()),
            "observe" => self.observe(G::observe(world), role),
            "inspect" if role == "inspector" => Ok(G::inspect(world)),
            "events" => self.page(&request.args),
            "takeover" if role == "human" => Ok(self.handoff(true)),
            "input" | "release" if role == "human" => self.human_input::<G>(request),
            "act" | "cancel" if role == "player" => self.player_action::<G>(world, request),
            _ => Err("forbidden"),
        }
    }

    fn observe(&self, mut view: Value, role: &str) -> Reply {
        view.as_object_mut()
            .ok_or("invalid_observation")?
            .retain(|k, _| matches!(k.as_str(), "self" | "entities" | "objective" | "ui"));
        view["tick"] = json!(self.tick);
        view["seq"] = json!(self.seq);
        view["driver"] = json!(self.driver());
        view["goal"] = json!(self.goal);
        if role == "player" && !self.human {
            view["lease"] = json!(self.lease);
        }
        Ok(view)
    }

    fn page(&self, args: &Value) -> Reply {
        let after = args["after"].as_u64().ok_or("invalid_arguments")?;
        let discarded = self.seq - self.events.len() as u64;
        let skip = after.min(self.seq).saturating_sub(discarded);
        let events: Vec<_> = self.events.iter().skip(skip as usize).collect();
        Ok(json!({"seq": self.seq, "lost": after < discarded, "events": events}))
    }

    fn human_input<G: Game>(&mut self, request: &Request) -> Reply {
        if !self.human || request.args["lease"] != self.lease {
            return Err("stale_lease");
        }
        if request.op == "release" {
            return Ok(self.handoff(false));
        }
        let mut keys = Vec::new();
        for item in request.args["keys"].as_array().ok_or("invalid_arguments")? {
            let key = item.as_str().ok_or("invalid_arguments")?;
            if !G::KEYS.contains(&key) || keys.iter().any(|k| k == key) {
                return Err("invalid_arguments");
            }
            keys.push(key.to_owned());
        }
        self.keys = keys;
        self.deadline = request.received + Duration::from_millis(400);
        Ok(json!({"tick": self.tick, "seq": self.seq}))
    }

    fn player_action<G: Game>(&mut self, world: &mut World, request: &Request) -> Reply {
        let args = &request.args;
        if self.human || args["lease"] != self.lease {
            return Err("stale_lease");
        }
        if request.op == "cancel" {
            self.cancel();
        } else {
            let action = args["action"].as_str().ok_or("invalid_arguments")?;
            if !G::ACTIONS.iter().any(|a| a.name == action) {
                return Err("unknown_action");
            }
            let effect = G::act(world, action, args["target"].as_str())?;
            self.cancel();
            match effect {
                Effect::Pursue(goal) => {
                    self.goal = goal;
                    self.event("started");
                }
                Effect::Done(kind) => self.event(kind),
            }
        }
        Ok(json!({"tick": self.tick, "seq": self.seq}))
    }
}
