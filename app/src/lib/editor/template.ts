/** Starter Python for a new config. The whole snippet is editable; the API checks on save that
 *  it still defines `def <name>(var, cohort)` for one of the concept's names. */
export function pyTemplate(name: string): string {
	return `def ${name}(var, cohort):\n    # your code …\n    # Assign output to var.data\n    return var.data\n`;
}
