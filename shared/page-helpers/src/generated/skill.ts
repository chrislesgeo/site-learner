/* eslint-disable */
// GENERATED from shared/skill.schema.json by scripts/gen-types.mjs. Do not edit; run `pnpm gen:types`.

/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "Identifier".
 */
export type Identifier = string;
/**
 * One element, described by several locators in preference order: role+name first, then alts (test id, label/text, CSS) as written.
 *
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "Target".
 */
export type Target = Target1 & {
  role?: string;
  /**
   * Accessible name. '/regex/flags' is a regular expression.
   */
  name?: string;
  alts?: string[];
};
export type Target1 =
  | {
      [k: string]: unknown | undefined;
    }
  | {
      alts: {
        [k: string]: unknown | undefined;
      };
    };
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "Hazard".
 */
export type Hazard =
  | {
      kind: "cookie_banner";
      dismiss: {
        op: "click";
        target: Target;
      };
    }
  | {
      kind: "final_button";
      page_type?: string;
      target: Target;
    }
  | {
      kind: "payment_page";
      url_pattern: string;
    };
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "ExtractField".
 */
export type ExtractField = ExtractField1 & {
  selector?: string;
  /**
   * Attribute to read; text content when absent.
   */
  attr?: string;
  role?: string;
  name?: string;
};
export type ExtractField1 = {
  [k: string]: unknown | undefined;
};
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "Step".
 */
export type Step =
  StepGoto | StepClick | StepHover | StepFill | StepSelect | StepPress | StepWait | StepExtract | StepAgentic;
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "ValueKind".
 */
export type ValueKind = string;
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "RecordingEvent".
 */
export type RecordingEvent =
  | {
      t: number;
      type: "navigate";
      url: string;
      page_type?: string | null;
    }
  | {
      t: number;
      type: "click";
      target: RecordedTarget;
    }
  | {
      t: number;
      type: "input" | "select";
      target: RecordedTarget;
      value?: string;
      value_kind: ValueKind;
      /**
       * select only: the <select>'s options when it changed (enum inference)
       *
       * @maxItems 100
       */
      options?: {
        value: string;
        label: string;
      }[];
    }
  | {
      t: number;
      type: "key";
      key: "Enter" | "Escape" | "Tab";
      target?: RecordedTarget;
    };

/**
 * site-learner skill, site and recording formats (SPEC §7). Use $defs/Site for sites/<domain>/site.json, $defs/Skill for sites/<domain>/skills/<id>.json, $defs/Recording for recordings/<id>.json. Rules that need more than one file (>=2 locators, every param used, ...) are static checks (SPEC §10), not schema.
 */
export interface SkillFormats {
  [k: string]: unknown | undefined;
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "Rect".
 */
export interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}
/**
 * Every locator the recorder captured for one element at action time (null when it had none).
 *
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "RecordedTarget".
 */
export interface RecordedTarget {
  role: string | null;
  name: string | null;
  testid: string | null;
  label: string | null;
  text: string | null;
  css: string | null;
  rect?: Rect;
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "PageType".
 */
export interface PageType {
  /**
   * Regex on the URL path + query.
   */
  url_pattern: string;
  landmarks: string[];
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "SitePoliteness".
 */
export interface SitePoliteness {
  min_interval_s?: number;
  max_pages_per_run?: number;
  backoff_initial_s?: number;
  backoff_max_s?: number;
  max_retries?: number;
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "Site".
 */
export interface Site {
  domain: string;
  automation: {
    status: "allowed" | "unclear" | "forbidden";
    checked: string;
    note: string;
  };
  cloud_ok: boolean;
  page_types: {
    [k: string]: PageType | undefined;
  };
  logged_in_marker: string[];
  hazards: Hazard[];
  challenge_markers: string[];
  politeness: SitePoliteness;
  stats: {
    runs: number;
    challenges: number;
    handoffs: number;
  };
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "Param".
 */
export interface Param {
  type: "string" | "enum" | "number" | "integer" | "boolean";
  required: boolean;
  description?: string;
  /**
   * @minItems 1
   */
  values?: [string, ...string[]];
  examples?: unknown[];
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "WaitCondition".
 */
export interface WaitCondition {
  page_type?: string;
  target?: Target;
  url_pattern?: string;
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "StepGoto".
 */
export interface StepGoto {
  op: "goto";
  url: string;
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "StepClick".
 */
export interface StepClick {
  op: "click";
  target: Target;
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "StepHover".
 */
export interface StepHover {
  op: "hover";
  target: Target;
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "StepFill".
 */
export interface StepFill {
  op: "fill";
  target: Target;
  value: string;
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "StepSelect".
 */
export interface StepSelect {
  op: "select";
  target: Target;
  value: string;
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "StepPress".
 */
export interface StepPress {
  op: "press";
  key: string;
  target?: Target;
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "StepWait".
 */
export interface StepWait {
  op: "wait";
  for: WaitCondition;
  timeout_s?: number;
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "StepExtract".
 */
export interface StepExtract {
  op: "extract";
  /**
   * Selector for repeated rows; fields are read inside each row (max 50).
   */
  list?: string;
  fields: {
    [k: string]: ExtractField | undefined;
  };
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "StepAgentic".
 */
export interface StepAgentic {
  op: "agentic";
  instruction: string;
  max_steps: number;
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "Assertion".
 */
export interface Assertion {
  min_count?: {
    selector: string;
    n: number;
  };
  exists?: Target;
  url_matches?: string;
  text_present?: string;
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "UsageLogEntry".
 */
export interface UsageLogEntry {
  date: string;
  outcome: "ok" | "fail" | "repaired" | "promoted" | "retired";
  broke?: string;
  fix?: string;
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "Skill".
 */
export interface Skill {
  id: Identifier;
  site: string;
  version: number;
  status: "active" | "candidate" | "retired";
  kind: "discover" | "navigate" | "extract" | "act";
  description: string;
  params: {
    [k: string]: Param | undefined;
  };
  pre: {
    page_types: string[];
    logged_in?: boolean;
  };
  fast_path?: {
    goto: string;
  };
  /**
   * @minItems 1
   */
  steps: [Step, ...Step[]];
  post: {
    page_type: string;
    assert: Assertion[];
  };
  final: boolean;
  final_target?: Target;
  /**
   * @minItems 1
   */
  hosts: ["extension" | "cloud", ...("extension" | "cloud")[]];
  source: {
    kind: "demonstration" | "devtools_import" | "repair" | "mined" | "exploration" | "hand_written";
    recording_id?: string;
  };
  stats: {
    runs: number;
    fails: number;
    steps_total: number;
    agentic_steps: number;
    last_ok: string | null;
  };
  usage_log: UsageLogEntry[];
}
/**
 * This interface was referenced by `SkillFormats`'s JSON-Schema
 * via the `definition` "Recording".
 */
export interface Recording {
  recording_id: string;
  site: string;
  name: Identifier;
  goal: string;
  events: RecordingEvent[];
  snapshots: {
    t: number;
    url: string;
    refs: string;
  }[];
  final_target: RecordedTarget | null;
}
