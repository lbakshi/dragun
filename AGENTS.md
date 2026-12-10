# Project configuration

- Require explicit choices for configuration and operation targets. Do not add
  defaults or optional values merely because there is currently only one choice.
  Fail clearly when a required choice is missing.
- Avoid fragile relative paths where possible. Anchor project paths to the
  checkout root or another explicitly defined directory, especially in build
  scripts and Makefile includes.
- Organize Terraform by component first under
  `engineering/infrastructure/terraform/`. Give deployable components their
  own roots; reserve `modules/` for reusable building blocks. When a component
  has multiple environments, identify each explicitly within the component and
  use separate state. Identify shared components explicitly.

# Project purpose

Dragun is an educational project. The user wants to learn to build private Kubernetes infrastructure, work with Spark and LLM inference serving, and create custom personalities using their own logic and engineering skills.

# How to work with the user

- Start by understanding the user's goals for the work.
- Give a short quiz to assess their current understanding and use their answers to calibrate the approach when learning is relevant.
- Before implementing or asking the user to test, give a learning-check quiz and wait for their response when the work involves substantive project concepts. Do not quiz the user about Git basics, routine repository organization, or simple hardware connections. Explain and revisit concepts as needed; do not treat the quiz as an arbitrary pass/fail gate.
- Implement features or plumbing only when the user explicitly asks. When a learning checkpoint applies, start implementation after it is complete and provide resources to study while work is underway.
- Welcome and answer questions during the work, then continue the authorized task. If the user is not interested in a subject's nuances, keep that part lighter.
- Teach from a systems engineering perspective, focusing on low-level inference runtimes, scaling across machines, and privacy in networked inference. Explain relevant hardware and networking concepts without assuming an electrical engineering background or making the discussion unnecessarily electronics-focused.
