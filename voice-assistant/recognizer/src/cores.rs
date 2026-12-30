//! Using the processor well: one thread on each real core.
//!
//! Most processors show every core twice ("hyper-threading"): one with 6 real cores looks like 12. Speech recognition
//! keeps a core fully busy, so a second thread on the same core has to share it and brings nothing. That is why we
//! count the real cores and stay on one thread for each of them.
//!
//! Only Linux tells us which threads share a core in a simple way. Elsewhere we use half of the threads we see and let
//! the system place them.

/// Moves the program onto the real cores and returns how many there are.
///
/// Call this before any speech model is loaded: threads that start later stay on the same cores as this one.
#[cfg(target_os = "linux")]
pub fn use_real_cores() -> usize {
    let real = linux::real_cores(&linux::allowed(), linux::threads_of_core);
    if real.is_empty() || !linux::stay_on(&real) {
        return half_of_the_threads();
    }
    real.len()
}

#[cfg(not(target_os = "linux"))]
pub fn use_real_cores() -> usize {
    half_of_the_threads()
}

/// A careful guess for when the real cores are unknown: never fewer than one.
fn half_of_the_threads() -> usize {
    std::thread::available_parallelism().map_or(1, |threads| (threads.get() / 2).max(1))
}

#[cfg(target_os = "linux")]
mod linux {
    use std::collections::BTreeMap;

    /// Linux keeps the list of allowed processors as a row of bits. This has room for 1,024 of them, the usual size.
    type ProcessorSet = [u64; 16];

    // Two functions of the C library that every Linux program already has. They read and set which processors a program
    // may run on. Process number 0 means "this program".
    unsafe extern "C" {
        fn sched_getaffinity(process: i32, size: usize, set: *mut u64) -> i32;
        fn sched_setaffinity(process: i32, size: usize, set: *const u64) -> i32;
    }

    /// The numbers of the processors this program may use. Empty when Linux does not say.
    pub fn allowed() -> Vec<usize> {
        let mut set: ProcessorSet = [0; 16];
        // SAFETY: `set` is as large as the size we pass, and lives until the call returns.
        if unsafe { sched_getaffinity(0, size_of::<ProcessorSet>(), set.as_mut_ptr()) } != 0 {
            return Vec::new();
        }
        (0..set.len() * 64).filter(|number| set[number / 64] >> (number % 64) & 1 == 1).collect()
    }

    /// Keeps this program on these processors only. False when Linux refuses.
    pub fn stay_on(processors: &[usize]) -> bool {
        let mut set: ProcessorSet = [0; 16];
        for number in processors {
            set[number / 64] |= 1 << (number % 64);
        }
        // SAFETY: `set` is as large as the size we pass, and Linux only reads it.
        unsafe { sched_setaffinity(0, size_of::<ProcessorSet>(), set.as_ptr()) == 0 }
    }

    /// Which processors are the same real core, in Linux's own words: "0,6" means that 0 and 6 are one core.
    pub fn threads_of_core(processor: usize) -> Option<String> {
        std::fs::read_to_string(format!("/sys/devices/system/cpu/cpu{processor}/topology/thread_siblings_list")).ok()
    }

    /// One processor number for each real core: the lowest of those that share it.
    pub fn real_cores(allowed: &[usize], threads_of_core: impl Fn(usize) -> Option<String>) -> Vec<usize> {
        let mut cores = BTreeMap::new();
        for &number in allowed {
            // if Linux does not know, we count the processor as a core of its own
            let core = threads_of_core(number).unwrap_or_else(|| format!("unknown {number}"));
            cores.entry(core).or_insert(number);
        }
        let mut lowest: Vec<usize> = cores.into_values().collect();
        lowest.sort_unstable();
        lowest
    }

    #[cfg(test)]
    mod tests {
        use super::real_cores;

        #[test]
        fn takes_each_core_once() {
            // four threads on two cores: 0 and 2 share one, 1 and 3 the other
            let pairs = |number: usize| Some(if number % 2 == 0 { "0,2".into() } else { "1,3".into() });
            assert_eq!(real_cores(&[0, 1, 2, 3], pairs), [0, 1]);
            assert_eq!(real_cores(&[2, 3], pairs), [2, 3]); // only the second thread of each is allowed
            assert_eq!(real_cores(&[4, 5], |_| None), [4, 5]); // unknown: every processor counts
        }
    }
}
