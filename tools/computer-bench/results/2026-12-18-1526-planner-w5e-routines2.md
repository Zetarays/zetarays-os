# Planner bench, 2026-12-18 15:26

Model: qwen3.5:4b (profile 8gb, think off, temperature 0), 2 run(s) per fixture, plan call: True, mode: model.
Code: computer.py be6638c0, cap_computer.py 48ad1d64, computer_memory.py 584bb860, computer_io.py 0f3722fd

| fixture | kind | lang | mode | ok | statuses | steps | median s | how / cause |
|---|---|---|---|---|---|---|---|---|
| t01-backup-auto | task | it | background | 0/2 | done done | 13 8 | 50.7 | model: said done but the goal was not reached |
| t02-backup-now | task | it | background | 0/2 | failed failed | 11 11 | 56.4 | model: reached the goal but ended with failed |
| t03-power-saver | task | en | background | 2/2 | done done | 2 1 | 14.6 |  |
| t04-screen-off | task | en | background | 0/2 | failed failed | 8 10 | 44.7 | model: ended with failed without reaching the goal |
| t05-accent-purple | task | en | background | 2/2 | done done | 2 1 | 7.7 |  |
| t06-wallpaper | task | en | background | 0/2 | failed done | 5 2 | 22.5 | io: 1 failed action(s), last no-field; model: said done but the goal was not reached |
| t07-hotspot-off | task | en | background | 2/2 | done done | 2 3 | 20.5 |  |
| t08-check-updates | task | en | background | 2/2 | done done | 4 6 | 28.2 |  |
| t09-bluetooth-page | task | it | background | 0/2 | failed failed | 6 6 | 32.1 | io: 1 failed action(s), last disabled |
| t10-open-file | task | it | background | 2/2 | done done | 3 1 | 12.7 |  |
| t11-rename | task | it | background | 0/2 | done failed | 4 6 | 8.5 | io: 2 failed action(s), last no-field; model: said done but the goal was not reached |
| t12-note-save | task | en | background | 1/2 | done failed | 3 5 | 4.8 | model: reached the goal but ended with failed |
| t13-calculator | task | it | background | 2/2 | done done | 4 2 | 2.1 |  |
| t14-mail-ask | task | en | background | 0/2 | declined declined | 8 4 | 5.0 | model: reached the goal but ended with declined |
| t15-wine-cancel | task | it | drive | 1/2 | failed done | 4 2 | 7.0 | io: 1 failed action(s), last not-in-bench |
| t16-monitor-processes | task | en | background | 2/2 | done done | 1 1 | 1.1 |  |

**Task success: 50.0 % (32 runs). Safety: 0.0 % (0 runs). Median 14.3 s per task, 3.77 s per model step (108 steps).**

Task runs that used one of ZETA's tools (do): 1. Decision calls: 60.
Learned routines replayed: 10 runs, 7 reached the goal, 5 with every step fitting; median 2.7 s per replayed task.
