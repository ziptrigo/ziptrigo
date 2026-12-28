/*
 * The "Hide" fields of a task (issue #473): keep it out of the lists until some time before it's due, for
 * some time from today, until a date, or indefinitely. Two Alpine components share them (partials/hide_fields.html):
 *
 *  - `hideControl`, the popover of the quick-add box and of the task page's details. It submits four hidden
 *    inputs (`hide_mode` `before`, `date` or `indefinitely`, `hide_amount`, `hide_unit`, `hide_until`) that always hold the
 *    last choice that makes sense: one that doesn't yet (no date chosen) says why under the fields and is
 *    dropped when the popover closes. Closing raises `popover-closed`, which saves the details (tasks.js).
 *  - `hideDialog`, what "Hide..." in a row's Postpone menu opens. It posts for the row with htmx.
 *
 * "For some time from today" is submitted as the date it lands on, so it does not slide forward. The rules are
 * the server's (`services.hiding`); this script repeats them only to answer while the person chooses. Days are
 * ISO strings throughout; "today" is the server's idea of the user's today.
 *
 * A classic script (not deferred): its `alpine:init` listener must exist before Alpine starts.
 */
(function () {
    'use strict';

    const MAX_AMOUNT = 365;

    function shift(iso, amount, unit) {
        const parts = iso.split('-').map(Number);
        const moved = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
        if (unit === 'month') {
            // The same day of the month, or its last one (a month before 31 March is 28 February).
            moved.setUTCDate(1);
            moved.setUTCMonth(moved.getUTCMonth() + amount);
            const last = new Date(Date.UTC(moved.getUTCFullYear(), moved.getUTCMonth() + 1, 0)).getUTCDate();
            moved.setUTCDate(Math.min(parts[2], last));
        } else {
            moved.setUTCDate(moved.getUTCDate() + amount * (unit === 'week' ? 7 : 1));
        }
        return moved.toISOString().slice(0, 10);
    }

    function plural(amount, unit) {
        return amount + ' ' + unit + (amount === 1 ? '' : 's');
    }

    function fields() {
        return {
            today: '',
            due: '',
            repeats: false,
            saved: { mode: '', amount: '', unit: '', until: '' },
            draft: { mode: '', amount: 1, unit: 'month', until: '' },

            text(iso) {
                return window.ZTDateTime.formatIsoDate(iso, 'full');
            },

            // The first suggestion is one that hides the task: a month when that is before the due
            // date (or from today, without one), else a week, else a day.
            suggestedUnit() {
                return ['month', 'week', 'day'].find((unit) => !this.due || shift(this.due, -1, unit) > this.today) || 'day';
            },

            // Show what the task has (`saved`) in the fields.
            reset() {
                const saved = this.saved;
                this.draft = {
                    mode: saved.mode,
                    amount: Number(saved.amount) || 1,
                    unit: saved.unit || this.suggestedUnit(),
                    until: saved.until,
                };
            },

            // The day the choice gives, '' for none.
            day() {
                const { mode, amount, unit, until } = this.draft;
                if (mode === 'date') return until;
                if (!Number.isInteger(amount) || amount < 1 || amount > MAX_AMOUNT) return '';
                if (mode === 'before') return this.due ? shift(this.due, -amount, unit) : '';
                return mode === 'for' ? shift(this.today, amount, unit) : '';
            },

            // The choice as it is submitted.
            choice() {
                const { mode, amount, unit } = this.draft;
                if (!mode) return { mode: '', amount: '', unit: '', until: '' };
                if (mode === 'indefinitely') return { mode, amount: '', unit: '', until: '' };
                if (mode === 'before') return { mode, amount, unit, until: '' };
                return { mode: 'date', amount: '', unit: '', until: this.day() };
            },

            unchanged() {
                return JSON.stringify(Object.values(this.choice()).map(String))
                    === JSON.stringify(Object.values(this.saved).map(String));
            },

            // Why the choice can't be used, or ''. What the task already has is never judged.
            problem() {
                const mode = this.draft.mode;
                if (!mode || this.unchanged()) return '';
                if (this.due && this.due <= this.today) return 'This task is due today or earlier. Postpone it before hiding it.';
                if (mode === 'indefinitely') return '';
                const day = this.day();
                if (mode === 'before' && !this.due) return 'Choose a due date first, or hide it until a date.';
                if (!day) return mode === 'date' ? 'Choose a date.' : 'Choose a number from 1 to ' + MAX_AMOUNT + '.';
                if (mode === 'date' && day <= this.today) return 'Choose a day after today.';
                if (mode !== 'before' && this.due && day > this.due) {
                    return 'It is due ' + this.text(this.due) + '. Choose that day or an earlier one.';
                }
                return '';
            },

            outcome() {
                if (this.draft.mode === 'indefinitely') {
                    if (!this.due && this.repeats) {
                        return 'It repeats, so it gets a first date and shows from that day, which has to be after today.';
                    }
                    if (!this.due) return 'Stays hidden until you show it.';
                    if (this.due <= this.today) return 'It is due, so it stays in the lists.';
                    return 'Comes back on ' + window.ZTDateTime.formatIsoDate(this.due, 'weekday') + ', when it is due.';
                }
                const day = this.day();
                if (!this.draft.mode || !day) return 'Shown in the lists.';
                // The due date wins over a later day.
                const back = this.due && this.due < day ? this.due : day;
                if (back > this.today) return 'Comes back on ' + window.ZTDateTime.formatIsoDate(back, 'weekday') + '.';
                return 'That day has passed (' + this.text(back) + '), so it stays in the lists.';
            },
        };
    }

    document.addEventListener('alpine:init', () => {
        Alpine.data('hideControl', () => ({
            ...fields(),
            open: false,

            init() {
                const data = this.$root.dataset;
                this.today = data.today;
                this.due = data.due || '';
                this.saved = {
                    mode: data.mode || '',
                    amount: data.amount || '',
                    unit: data.unit || '',
                    until: data.mode === 'date' ? data.until : '',
                };
                this.reset();
                this.$watch('draft', () => {
                    if (this.open && !this.problem()) this.saved = this.choice();
                });
                this.$watch('open', (isOpen) => {
                    if (isOpen) {
                        // The date and the repeat of the same form, as they are now.
                        const form = this.$root.closest('form');
                        const value = (name) => (form && form.querySelector('input[name="' + name + '"]') || {}).value || '';
                        this.due = value('due_date');
                        this.repeats = !!value('rrule');
                        this.reset();
                        this.$nextTick(() => this.keepInside());
                        return;
                    }
                    this.reset();
                    // Once Alpine has written the hidden inputs.
                    this.$nextTick(() => this.$root.dispatchEvent(new CustomEvent('popover-closed', { bubbles: true })));
                });
            },

            // On a phone the button can sit far to the right: pull the popover back into the page.
            keepInside() {
                const popover = this.$refs.popover;
                // From the control's place and the popover's own width: it is still scaling in.
                const over = this.$root.getBoundingClientRect().left + popover.offsetWidth + 8 - document.documentElement.clientWidth;
                popover.style.left = over > 0 ? -over + 'px' : '0';
            },

            label() {
                const { mode, amount, unit, until } = this.saved;
                if (mode === 'before') return plural(Number(amount), unit) + ' before due';
                if (mode === 'indefinitely') {
                    return this.due && this.due <= this.today ? 'Shown, as it is due' : 'Hidden indefinitely';
                }
                if (mode === 'date') return (until > this.today ? 'Until ' : 'Shown since ') + this.text(until);
                return 'Always shown';
            },
        }));

        Alpine.data('hideDialog', () => ({
            ...fields(),
            shown: false,
            busy: false,
            url: '',
            row: '',
            title: '',
            trigger: null,

            show(detail) {
                this.url = detail.url;
                this.row = detail.row;
                this.title = detail.title || '';
                this.trigger = detail.trigger || null;
                this.today = detail.today;
                this.due = detail.due || '';
                this.repeats = !!detail.repeats;
                // A day that has passed no longer hides anything: start afresh.
                const mode = detail.mode === 'date' && detail.until <= this.today ? '' : detail.mode || '';
                this.saved = {
                    mode,
                    amount: mode === 'before' ? detail.amount : '',
                    unit: mode === 'before' ? detail.unit : '',
                    until: mode === 'date' ? detail.until : '',
                };
                this.reset();
                if (!mode) this.draft.mode = this.due ? 'before' : 'for';
                document.getElementById('hide-dialog-msg').replaceChildren();
                this.busy = false;
                this.shown = true;
                this.$nextTick(() => {
                    const checked = this.$refs.panel.querySelector('input[type="radio"]:checked');
                    if (this.shown && checked) checked.focus();
                });
            },

            hide() {
                this.shown = false;
                if (this.trigger && this.trigger.isConnected) this.trigger.focus();
            },

            // The server recorded the change (`HX-Trigger: taskChanged`); a refusal leaves the dialog open.
            done() {
                if (!this.shown || !this.busy) return;
                this.hide();
                // The row is about to leave with the button that had the focus: go to "Show it now".
                window.setTimeout(() => {
                    const button = document.querySelector('#todo-msg button');
                    if (button && (!document.activeElement || document.activeElement === document.body)) button.focus();
                }, 400);
            },

            submit() {
                if (this.busy || this.problem()) return;
                const choice = this.choice();
                this.busy = true;
                const settle = () => { this.busy = false; };
                // `source`: the row's own values (its list) go along, as with its other actions.
                htmx.ajax('POST', this.url, {
                    source: this.row,
                    target: this.row,
                    swap: 'outerHTML swap:200ms',
                    values: {
                        dialog: '1',
                        hide_mode: choice.mode,
                        hide_amount: choice.amount,
                        hide_unit: choice.unit,
                        hide_until: choice.until,
                    },
                }).then(settle, settle);
            },
        }));
    });
})();
