import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

// Load the browser ES module as an isolated data module so this test works on
// Node versions that do not support --experimental-default-type=module.
// The tested exports are pure; browser-only imports are unused by these tests.
const sourcePath = new URL("../../frontend/js/ddl-pool.js", import.meta.url);
const source = readFileSync(sourcePath, "utf8");
const standaloneSource = source.replace(/^import\s+.*?;\s*$/gm, "");
if (/^import\s/m.test(standaloneSource)) {
    throw new Error("Unable to isolate ddl-pool.js imports for coordinate tests.");
}
const moduleUrl = `data:text/javascript;base64,${Buffer.from(standaloneSource, "utf8").toString("base64")}`;
const { layout, projectDeadline } = await import(moduleUrl);

const NOW = Date.parse("2030-01-01T00:00:00.000Z");
const base = {
    id: 1,
    title: "test",
    completion_status: "pending",
    parent_id: null,
    priority: 5,
};

function position(priority, dueHours) {
    const item = projectDeadline({
        ...base,
        priority,
        due_at: dueHours === null
            ? null
            : new Date(NOW + dueHours * 60 * 60 * 1000).toISOString(),
    }, NOW);
    return { item, point: layout([item], 1000, 500, false)[0] };
}

const tests = [
    ["priority 5 is highest and priority 0 is lowest on the Y axis", () => {
        const points = [5, 4, 3, 2, 1, 0].map((priority) => position(priority, 12).point);
        for (let index = 1; index < points.length; index += 1) {
            assert.ok(points[index - 1].y < points[index].y);
        }
    }],
    ["deadline urgency is monotonic within the urgent quadrant", () => {
        const soon = position(5, 1);
        const later = position(5, 12);
        const threshold = position(5, 48);
        assert.equal(soon.item.quadrant, "q1");
        assert.equal(later.item.quadrant, "q1");
        assert.equal(threshold.item.quadrant, "q1");
        assert.ok(soon.point.x < later.point.x);
        assert.ok(later.point.x < threshold.point.x);
    }],
    ["overdue deadlines are leftmost and non-urgent deadlines are on the right", () => {
        const overdue = position(5, -4);
        const urgent = position(5, 1);
        const notUrgent = position(5, 72);
        const twoWeeks = position(5, 24 * 14);
        const farFuture = position(5, 24 * 90);
        const noDeadline = position(5, null);
        assert.equal(overdue.item.urgency, "overdue");
        assert.ok(overdue.point.x < urgent.point.x);
        assert.equal(notUrgent.item.quadrant, "q2");
        assert.ok(notUrgent.point.x < twoWeeks.point.x);
        assert.ok(twoWeeks.point.x < farFuture.point.x);
        assert.equal(noDeadline.item.quadrant, "q2");
        assert.ok(farFuture.point.x < noDeadline.point.x);
    }],
    ["adding nearby tasks never moves an existing task away from its true coordinates", () => {
        const first = projectDeadline({
            ...base, id: 10, priority: 4,
            due_at: new Date(NOW + 10 * 60 * 60 * 1000).toISOString(),
        }, NOW);
        const second = projectDeadline({
            ...base, id: 11, priority: 4,
            due_at: new Date(NOW + 11 * 60 * 60 * 1000).toISOString(),
        }, NOW);
        const alone = layout([first], 1000, 500, false)[0];
        const together = layout([first, second], 1000, 500, false)[0];
        assert.equal(together.x, alone.x);
        assert.equal(together.y, alone.y);
    }],
];

let failed = 0;
for (const [name, run] of tests) {
    try {
        run();
        process.stdout.write(`PASS ${name}\n`);
    } catch (error) {
        failed += 1;
        process.stderr.write(`FAIL ${name}\n${error.stack || error}\n`);
    }
}

if (failed > 0) {
    process.stderr.write(`${failed} of ${tests.length} quadrant coordinate tests failed.\n`);
    process.exitCode = 1;
} else {
    process.stdout.write(`${tests.length} quadrant coordinate tests passed.\n`);
}
