import type { JsonSchema } from "$lib/types";

// `oneOf` / `anyOf` mean two different things in the cub_hdp schemas:
// - on a value, a choice of shapes (`drug`: one name or a list of names);
// - next to `properties`, a rule on that object (`medication` needs `drug` or `atc`).
// The form and the view offer a shape picker for the first and only state the rule for the second.

/** The alternative shapes a node offers, or null when it offers none. */
export function shapeBranches(s: JsonSchema): JsonSchema[] | null {
	if (s.properties) return null;
	const b = s.oneOf ?? s.anyOf;
	return Array.isArray(b) && b.length ? b : null;
}

/** The field sets an object accepts when its `oneOf` / `anyOf` only lists required fields
 *  (e.g. `[["drug"], ["atc"]]`); empty otherwise. */
export function requiredAlternatives(s: JsonSchema): string[][] {
	if (!s.properties) return [];
	const b = s.oneOf ?? s.anyOf;
	if (!Array.isArray(b) || !b.length) return [];
	const sets = b.map((x) => x.required ?? []);
	return sets.every((r) => r.length) ? sets : [];
}

/** "drug or atc", "drug or atc + route", for a hint under the object. */
export function describeAlternatives(sets: string[][]): string {
	return sets.map((r) => r.join(" + ")).join(" or ");
}
