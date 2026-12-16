#![forbid(unsafe_code)]

mod binding;

use bevy_app::{AppExit, Last, ScheduleRunnerPlugin};
use bevy_ecs::prelude::*;
use binding::Binding;
use playrelay_bevy::{Game, Seat, relay};
use std::{path::PathBuf, time::Duration};

fn exit_on_detach(seat: Res<Seat>, mut exits: MessageWriter<AppExit>) {
    if seat.stopped() {
        exits.write(if seat.failed() {
            AppExit::error()
        } else {
            AppExit::Success
        });
    }
}

fn main() -> AppExit {
    let mut args = std::env::args_os().skip(1);
    let ticket = args.next().map(PathBuf::from);
    let Some(ticket) = ticket.filter(|p| p.is_absolute() && args.next().is_none()) else {
        eprintln!("usage: playrelay-runner /absolute/path/to/adapter.json");
        return AppExit::error();
    };
    let Some(period) = Duration::from_secs(1)
        .checked_div(Binding::RATE)
        .filter(|period| !period.is_zero())
    else {
        eprintln!("Game binding unavailable: invalid update rate");
        return AppExit::error();
    };
    let Some(mut app) = binding::build() else {
        eprintln!("Game binding unavailable: check the app and player resource");
        return AppExit::error();
    };
    app.add_plugins(ScheduleRunnerPlugin::run_loop(period))
        .add_plugins(relay::<Binding>(ticket))
        .add_systems(Last, exit_on_detach)
        .run()
}
