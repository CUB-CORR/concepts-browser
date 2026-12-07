<script lang="ts">
	// Rename = point a new identifier at the concept, then retire the old one. Two writes, in
	// that order, so the concept is never nameless in between and the old name keeps resolving
	// afterwards — nothing is renamed in place (see api/routers/pointers.py).
	//
	// The exception is `inPlace`: a concept that was never published (unconfigured, or drafts
	// only) under a name typed in the app. Nobody can have used that name yet, so the dialog
	// rewrites it with a single PATCH and the old spelling simply disappears — fixing a typo
	// in a fresh concept does not leave a retired misspelling behind.
	//
	// A display name is a label, not an identity: changing only it is always an in-place edit,
	// whatever the concept's state, so the dialog doubles as the way to relabel a concept.
	//
	// The concept's one-line description is edited here too: like the names it is a
	// concept-level label shown at the top of the page, editable at any time.
	//
	// The one thing the user has to decide is what a collision means: an identifier that is
	// already live for *another* concept is refused until they say they mean to form a group,
	// which is what the second step of this dialog asks.
	import { enhance, applyAction } from "$app/forms";
	import { invalidateAll } from "$app/navigation";
	import { Textarea } from "$lib/components/ui/textarea";
	import { Button } from "$lib/components/ui/button";
	import { Badge } from "$lib/components/ui/badge";
	import { Input } from "$lib/components/ui/input";
	import { Label } from "$lib/components/ui/label";
	import * as Dialog from "$lib/components/ui/dialog";
	import * as Alert from "$lib/components/ui/alert";
	import { conceptContext } from "$lib/concept-context";
	import { toast } from "svelte-sonner";
	import PencilIcon from "@lucide/svelte/icons/pencil";
	import TriangleAlertIcon from "@lucide/svelte/icons/triangle-alert";
	import LoaderIcon from "@lucide/svelte/icons/loader-circle";
	import ArrowRightIcon from "@lucide/svelte/icons/arrow-right";
	import type { NameExistsConflict } from "$lib/types";

	let {
		taxonomy,
		name,
		pointerId,
		inPlace = false,
		currentDisplayName = null,
		currentDescription = null,
	}: {
		/** The taxonomy and name this page was reached by — the pointer being replaced. */
		taxonomy: string;
		name: string;
		/** Id of that pointer; null when the page has none to retire (nothing to rename). */
		pointerId: number | null;
		/** Rewrite the name instead of add-then-retire; the API refuses it once published. */
		inPlace?: boolean;
		/** The pointer's current display name, pre-filled when renaming in place. */
		currentDisplayName?: string | null;
		/** The concept's current one-line description. */
		currentDescription?: string | null;
	} = $props();

	const concept = conceptContext();

	let open = $state(false);
	let identifier = $state("");
	let displayName = $state("");
	let description = $state("");
	let busy = $state(false);
	let errorMsg = $state<string | null>(null);
	// Set once the API has said the name is taken; the submit then re-sends confirmed.
	let conflict = $state<NameExistsConflict | null>(null);

	const renaming = $derived(identifier.trim() !== name);
	const relabelling = $derived(displayName.trim() !== (currentDisplayName ?? ""));
	const redescribing = $derived(description.trim() !== (currentDescription ?? ""));
	// Only a new identifier on a published (or imported) name needs add-then-retire.
	const editInPlace = $derived(inPlace || !renaming);

	function reset() {
		// Start from the current spelling and label: most edits are a small fix to one of them.
		identifier = name;
		displayName = currentDisplayName ?? "";
		description = currentDescription ?? "";
		errorMsg = null;
		conflict = null;
		busy = false;
	}
</script>

<Dialog.Root bind:open onOpenChange={() => reset()}>
	<Dialog.Trigger>
		{#snippet child({ props })}
			<Button {...props} variant="outline" size="sm" class="w-full" disabled={pointerId == null}>
				<PencilIcon class="size-4" /> Edit name and description
			</Button>
		{/snippet}
	</Dialog.Trigger>

	<Dialog.Content class="sm:max-w-lg">
		<Dialog.Header>
			<Dialog.Title>Edit <span class="font-mono">{name}</span></Dialog.Title>
			<Dialog.Description>
				{#if !renaming}
					The display name and description are labels and change in place. Change the name in
					{taxonomy} to rename the concept.
				{:else if inPlace}
					This concept has not been published yet, so the name is changed in place:
					<span class="font-mono">{name}</span> stops resolving and is not kept as a retired name.
				{:else}
					The new name is registered first, then <span class="font-mono">{name}</span> is retired.
					The old name keeps resolving to this concept — links and pinned versions stay valid.
				{/if}
			</Dialog.Description>
		</Dialog.Header>

		<form
			method="POST"
			action={editInPlace ? "?/renameInPlace" : "?/rename"}
			class="flex flex-col gap-4"
			use:enhance={() => {
				busy = true;
				return async ({ result }) => {
					busy = false;
					if (result.type === "failure") {
						const data = result.data as
							| { error?: string; conflict?: NameExistsConflict }
							| undefined;
						conflict = data?.conflict ?? null;
						errorMsg = conflict ? null : (data?.error ?? "The rename failed.");
					} else if (result.type === "redirect" || result.type === "success") {
						toast.success(renaming ? `Renamed to ${identifier}` : "Saved");
						open = false;
						if (result.type === "success") await invalidateAll();
					}
					await applyAction(result);
				};
			}}
		>
			<input type="hidden" name="cid" value={concept.id} />
			<input type="hidden" name="taxonomy" value={taxonomy} />
			<input type="hidden" name="pointerId" value={pointerId} />
			<input type="hidden" name="confirm_group" value={conflict ? "true" : "false"} />
			<input type="hidden" name="name_changed" value={renaming || relabelling ? "true" : "false"} />
			<input type="hidden" name="description_changed" value={redescribing ? "true" : "false"} />

			<div class="flex flex-col gap-1.5">
				<Label for="rename-identifier">Name in {taxonomy}</Label>
				<Input
					id="rename-identifier"
					name="identifier"
					class="font-mono"
					bind:value={identifier}
					oninput={() => (conflict = null)}
					placeholder="e.g. serum_creatinine"
					required
				/>
			</div>

			<div class="flex flex-col gap-1.5">
				<Label for="rename-display">Display name</Label>
				<Input id="rename-display" name="display_name" bind:value={displayName} placeholder="optional" />
			</div>

			<div class="flex flex-col gap-1.5">
				<Label for="rename-description">Description</Label>
				<Textarea
					id="rename-description"
					name="description"
					rows={2}
					bind:value={description}
					placeholder="One line, shown under the name and in the concepts table"
				/>
			</div>

			{#if identifier && renaming}
				<p class="text-muted-foreground flex flex-wrap items-center gap-1.5 text-sm">
					<span class="font-mono line-through">{name}</span>
					<ArrowRightIcon class="size-3.5" />
					<span class="font-mono font-medium">{identifier}</span>
				</p>
			{/if}

			{#if errorMsg}
				<Alert.Root variant="destructive">
					<TriangleAlertIcon class="size-4" />
					<Alert.Title>{errorMsg}</Alert.Title>
				</Alert.Root>
			{/if}

			{#if conflict}
				<Alert.Root>
					<TriangleAlertIcon class="size-4" />
					<Alert.Title>
						<span class="font-mono">{conflict.name}</span> already names another concept
					</Alert.Title>
					<Alert.Description>
						<div class="flex flex-col gap-1.5">
							<span>
								Using it here makes the name point at both — a group. That is allowed, but it is
								never an accident: confirm below, or pick a different name.
							</span>
							<div class="flex flex-wrap gap-1.5">
								{#each conflict.members as m (m.id)}
									<Badge variant="outline" class="text-xs">
										<span class="font-mono">#{m.id}</span>
										{#if m.display_name}<span class="text-muted-foreground ml-1">{m.display_name}</span>{/if}
									</Badge>
								{/each}
							</div>
						</div>
					</Alert.Description>
				</Alert.Root>
			{/if}

			<Dialog.Footer>
				<Button
					type="submit"
					disabled={!identifier ||
						pointerId == null ||
						busy ||
						(!renaming && !relabelling && !redescribing)}
				>
					{#if busy}<LoaderIcon class="size-4 animate-spin" />{/if}
					{conflict ? "Create the group and rename" : renaming ? "Rename" : "Save"}
				</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
