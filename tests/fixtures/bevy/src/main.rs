use std::io::{self, BufRead};
use tidekeeper::Round;

fn main() -> io::Result<()> {
    let mut app = tidekeeper::app();
    println!("WASD: move 12 units; E: use. Enter a line of moves.");
    let mut lines = io::stdin().lock().lines();
    loop {
        let round = app.world().resource::<Round>();
        println!("{:?}: {}", round.position(), round.objective());
        let Some(target) = round.targets().next() else {
            return Ok(());
        };
        println!("{} at {:?}", target.label, target.position);
        let Some(line) = lines.next() else {
            return Ok(());
        };
        for key in line?.to_ascii_lowercase().chars() {
            let direction = match key {
                'a' => [-1, 0],
                'd' => [1, 0],
                'w' => [0, 1],
                's' => [0, -1],
                'e' => {
                    let mut round = app.world_mut().resource_mut::<Round>();
                    let target = round.targets().next();
                    if let Some(t) = target {
                        println!("{:?}", round.interact(t.id));
                    }
                    continue;
                }
                _ => continue,
            };
            for _ in 0..12 {
                app.world_mut().resource_mut::<Round>().steer(direction);
                app.update();
            }
        }
    }
}
