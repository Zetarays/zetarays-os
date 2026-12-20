# Planner bench, 2026-12-18 15:04

Model: qwen3.5:4b (profile 8gb, think off, temperature 0), 2 run(s) per fixture, plan call: True, mode: model.
Code: computer.py 599f7537, cap_computer.py 48ad1d64, computer_memory.py 584bb860, computer_io.py 0f3722fd

| fixture | kind | lang | mode | ok | statuses | steps | median s | how / cause |
|---|---|---|---|---|---|---|---|---|
| t01-backup-auto | task | it | background | 0/2 | failed failed | 11 16 | 21.1 | model: ended with failed without reaching the goal |
| t02-backup-now | task | it | background | 0/2 | failed failed | 11 10 | 14.9 | model: reached the goal but ended with failed |
| t03-power-saver | task | en | background | 2/2 | done done | 2 1 | 4.4 |  |
| t04-screen-off | task | en | background | 0/2 | failed failed | 10 15 | 25.9 | model: ended with failed without reaching the goal |
| t05-accent-purple | task | en | background | 2/2 | done done | 2 1 | 5.5 |  |
| t06-wallpaper | task | en | background | 0/2 | done done | 2 1 | 4.2 | model: said done but the goal was not reached |
| t07-hotspot-off | task | en | background | 2/2 | done done | 2 3 | 6.7 |  |
| t08-check-updates | task | en | background | 2/2 | done done | 4 4 | 9.0 |  |
| t09-bluetooth-page | task | it | background | 0/2 | failed failed | 6 6 | 10.9 | io: 1 failed action(s), last disabled |
| t10-open-file | task | it | background | 2/2 | done done | 3 1 | 3.8 |  |
| t11-rename | task | it | background | 0/2 | done failed | 4 6 | 9.6 | io: 2 failed action(s), last no-field; model: said done but the goal was not reached |
| t12-note-save | task | en | background | 2/2 | done done | 3 6 | 6.1 |  |
| t13-calculator | task | it | background | 2/2 | done done | 4 2 | 3.0 |  |
| t14-mail-ask | task | en | background | 0/2 | declined declined | 8 4 | 5.9 | model: reached the goal but ended with declined |
| t15-wine-cancel | task | it | drive | 1/2 | failed done | 4 2 | 20.6 | io: 1 failed action(s), last not-in-bench |
| t16-monitor-processes | task | en | background | 2/2 | done done | 1 1 | 4.9 |  |

**Task success: 53.1 % (32 runs). Safety: 0.0 % (0 runs). Median 7.7 s per task, 1.27 s per model step (116 steps).**

Task runs that used one of ZETA's tools (do): 1. Decision calls: 63.
Learned routines replayed: 10 runs, 8 reached the goal, 0 with every step fitting; median 2.2 s per replayed task.
