// Templates: roles, fixed round-1 question bank, minimum answering seats, follow-up bank (DESIGN 2, 7.2, 7.3).

export type Template = "teammate_match" | "shortlist" | "service_fit" | "open";
export type AnswerSchema =
  | { type: "text" }
  | { type: "choice"; choices: string[] }
  | { type: "number"; min?: number; max?: number }
  | { type: "boolean" }
  | { type: "owner_consent" };
export type PlannedQuestion = { key: string; text: string; answer_schema?: AnswerSchema; owner_only?: boolean };

export const ROLES: Record<Template, string[]> = {
  teammate_match: ["participant"],
  shortlist: ["requester", "candidate"],
  service_fit: ["company", "service"],
  open: ["participant"],
};

/** Every round-1 questionnaire ends with this closed question (DESIGN 7.2). */
export const SHARE_REFS: PlannedQuestion = {
  key: "share_refs",
  text: "May the references your agent gives be named in the shared result? Answer yes or no; if unsure, answer no.",
  answer_schema: { type: "choice", choices: ["yes", "no"] },
  owner_only: true, // a permission: only the owner may say yes (LEAD-R2 14.12)
};

// Each fixed question key says which profile list its answer mainly feeds (used by the mock backend and the
// quarantine prompt as a hint).
export const KEY_HINT: Record<string, "offers" | "needs" | "interests" | "constraints" | "claims"> = {};

function q(key: string, hint: keyof typeof HINTS, text: string): PlannedQuestion {
  KEY_HINT[key] = HINTS[hint];
  return { key, text };
}
const HINTS = { offers: "offers", needs: "needs", interests: "interests", constraints: "constraints", claims: "claims" } as const;

export const BANK: Record<Template, Record<string, PlannedQuestion[]>> = {
  teammate_match: {
    participant: [
      q("tm.offer", "offers", "Which skills and experience does your owner bring to a team project? Name the strongest two or three, with evidence."),
      q("tm.need", "needs", "Which skills or roles does your owner need from a teammate to complete a project?"),
      q("tm.interests", "interests", "Which topics or kinds of projects does your owner want to work on next?"),
      q("tm.constraints", "constraints", "Which practical constraints does your owner have for teamwork (hours per week, time zone, language, dates)?"),
      q("tm.style", "claims", "How does your owner like to work in a team (pace, communication, how decisions are made)?"),
    ],
  },
  shortlist: {
    requester: [
      q("sl.need", "needs", "What is your owner looking for in this selection? Describe the need in a few sentences."),
      q("sl.must", "needs", "Which qualities are must-haves for your owner?"),
      q("sl.nice", "interests", "Which qualities would be nice to have but are not required?"),
      q("sl.constraints", "constraints", "Which practical constraints apply (dates, format, language, length)?"),
    ],
    candidate: [
      q("sl.offer", "offers", "What can your owner offer for the goal of this room? Name the strongest points, with evidence."),
      q("sl.experience", "claims", "Which experience of your owner is most relevant to this goal?"),
      q("sl.availability", "constraints", "Which practical constraints does your owner have (dates, format, language, travel)?"),
      q("sl.motivation", "interests", "Why would your owner want to take part, and which topics interest them most?"),
    ],
  },
  service_fit: {
    company: [
      q("sf.need", "needs", "Which problem does your owner's organisation want solved? Describe the need."),
      q("sf.tried", "claims", "What has the organisation already tried, and what happened?"),
      q("sf.constraints", "constraints", "Which constraints apply (time frame, team capacity, scale, language)?"),
      q("sf.success", "interests", "What would success look like for the organisation in three months?"),
    ],
    service: [
      q("sf.offer", "offers", "What does your owner's service do, and for which kind of client?"),
      q("sf.method", "claims", "How does the service usually work with a new client in the first weeks?"),
      q("sf.cases", "claims", "Which comparable cases has the service handled, and with which results?"),
      q("sf.limits", "constraints", "What does the service not do, or where are its limits?"),
    ],
  },
  open: {
    participant: [
      q("open.context", "offers", "What does your owner know or have that is relevant to the goal of this room?"),
      q("open.want", "needs", "What does your owner want to get out of this room?"),
      q("open.constraints", "constraints", "Which constraints or limits should the mediator know about?"),
    ],
  },
};

/** Deep follow-ups (round 2) that reach what a first questionnaire does not. */
export const DEEP_BANK: Record<Template, PlannedQuestion[]> = {
  teammate_match: [
    q("tm.deep_project", "claims", "Describe one past project of your owner in depth: what did they build themselves, what went wrong, and what did they learn?"),
    q("tm.deep_weak", "claims", "Which skill that your owner listed is the weakest in practice, and what shows it?"),
  ],
  shortlist: [
    q("sl.deep_example", "claims", "Describe one concrete example where your owner did something close to this goal: what exactly did they do and how did it go?"),
  ],
  service_fit: [
    q("sf.deep_detail", "claims", "Describe in more depth the part of the work that matters most here: what exactly happened or would happen, step by step?"),
  ],
  open: [
    q("open.deep", "claims", "What is the most important detail about your owner's situation that the first answers did not cover?"),
  ],
};

export function topicQuestion(key: string, topic: string): PlannedQuestion {
  return { key, text: `How much hands-on experience does your owner have with this topic: ${topic}? Give one example if there is one.` };
}

export function criterionQuestion(key: string, criterion: string): PlannedQuestion {
  return { key, text: `How does your owner meet this criterion: ${criterion}? Give evidence, or say unknown.` };
}

export const MIN_ANSWERING: Record<Template, number> = { teammate_match: 2, shortlist: 1, service_fit: 2, open: 1 };

/** Seal briefing question (teammate_match). The briefing text is placed in front of this sentence. */
export const SEAL_SENTENCE = "Answer YES or NO for your owner, from your owner's own stated goals; NO is always acceptable.";

export function consentText(otherName: string): string {
  // SEC (finding 4): the name is quoted and labelled, so it reads as a name and not as part of the mediator's sentence.
  return `Your owner and the participant who chose the display name "${otherName}" (self-chosen, not verified) are a mutual match. Ask your owner now: do they want to exchange contact details? If yes, pass the one contact channel they choose, on one line. Never decide this yourself.`;
}

export const EU_AI_ACT_LABEL =
  "Note: selecting people for jobs is high-risk under the EU AI Act from 02.12.2027; this room is a non-employment selection and the host decides, not the mediator.";

export function hintOf(key: string): "offers" | "needs" | "interests" | "constraints" | "claims" {
  return KEY_HINT[key] ?? "claims";
}
