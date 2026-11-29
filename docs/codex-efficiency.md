# E02/E03: reasoning policy and command builder

All six model launchers in the controller use ai_quota.reasoning.exec_argv.
Existing quota admission, sandbox profiles, environment filtering, timeouts,
and independent reviews stay with the callers. Non-model sandbox commands
are unchanged. Trusted task enums select low for simple edits/documentation,
medium for maintenance/planning, high for review/science/algorithm/repair.
Legacy read-only and maintenance read-only calls conservatively use high.
No prompt-based classification, automatic escalation, or extra-high override
is enabled. CLI configuration is passed with -c model_reasoning_effort.
Live model compatibility and savings must be validated on the runner before
deployment; deterministic unit tests do not consume model quota.
