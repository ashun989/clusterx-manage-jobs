// Synthetic development fixtures, excluded from production builds.
export function mock(path: string, init?: RequestInit) {
  const url = new URL(path, "http://localhost"),
    now = Date.now();
  if (url.pathname === "/pool")
    return {
      snapshot_id: "demo",
      pool: {
        bins: [
          { size: 8, gpu: 2, cpu: 28, memory_gib: 240, count: 3 },
          { size: 8, gpu: 0, cpu: 0, memory_gib: 0, count: 247 },
        ],
      },
    };
  if (url.pathname === "/planning/history") {
    const ts = Math.floor(now / 3600000) * 3600;
    return {
      samples: 12,
      known: 12,
      hits: 6,
      rate: 0.5,
      first: ts - 39600,
      last: ts,
      cells: [{ day: 2, hour: 12, hits: 6, known: 12 }],
      points: Array.from({ length: 12 }, (_, i) => ({
        ts: ts - 3600 * (11 - i),
        fits: i % 3,
        free: i,
        whole: i,
        fragments: i,
        waiting: i,
        standard: i,
      })),
    };
  }
  if (url.pathname === "/planning/estimate") {
    const { gpu, nodes, user } = JSON.parse(String(init?.body)),
      count = gpu <= 2 ? 3 : 0;
    return {
      fits: count >= nodes,
      flags: "",
      checks: [
        ["gpu", nodes * gpu, 160],
        ["cpu", nodes * gpu * 14, 2000],
        ["memory", nodes * gpu * 120, 17000],
        ["pool", nodes * gpu, 6],
        ["nodes", nodes, count],
      ].map(([resource, need, remaining]) => ({
        resource,
        need,
        remaining,
        shortfall: Math.max(0, Number(need) - Number(remaining)),
      })),
      group: user
        ? {
            name: "demo",
            current: 48,
            after: 48 + nodes * gpu,
            quota: 80,
            personal: 16,
            other_waiting: 32,
          }
        : null,
      alternatives: [{ nodes: 1, gpu: 2 }],
    };
  }
  const telemetry = {
    gpu_compute_util_avg_pct: 64.3,
    gpu_memory_util_avg_pct: 48,
    gpu_power_avg_w: 233,
    reported_gpu_count: 240,
    compute_reported_gpu_count: 240,
  };
  const usage = {
    training_gpu: 0,
    inference_gpu: 0,
    development_gpu: 0,
    machines: 0,
    spot_cpu: 0,
    spot_memory: 0,
    waiting: 0,
    violations: 0,
  };
  const users = Array.from({ length: 20 }, (_, i) => ({
    usage: { ...usage, training_gpu: i < 15 ? 16 : 0, waiting: i < 5 ? 1 : 0 },
    user: "researcher-" + (i + 1),
    group: "team-" + (1 + (i % 5)),
    allocated_gpu: i < 15 ? 16 : 0,
    waiting_gpu: i < 5 ? 8 : 0,
    telemetry,
    workload_count: i < 5 ? 2 : i < 15 ? 1 : 0,
  }));
  const groups = Array.from({ length: 5 }, (_, i) => ({
    group: "team-" + (i + 1),
    usage: { ...usage, training_gpu: 48, waiting: 1 },
    members: users.filter((_, k) => k % 5 === i).map((u) => u.user),
    allocated_gpu: 48,
    waiting_gpu: 8,
    gpu_quota: 80,
    extra_gpu: 0,
    status: "compliant",
    coordinate_with: [],
    telemetry,
  }));
  const tasks = Array.from({ length: 20 }, (_, i) => ({
    ...users[i % 15],
    workload_id: "task" + i,
    workload_uid: "task" + i,
    workload_name: "vision-stage-" + i,
    resource_name: "vision-" + i,
    type: "trainingJob",
    cpu_spot: false,
    queue_key: "elastic" as const,
    resource_basis: "workers",
    instances: i < 15 ? 2 : 0,
    requested_cpu: 112,
    requested_memory_gib: 960,
    stage: i < 15 ? "RUNNING" : "WAITING",
    total_gpu: i < 15 ? 16 : 0,
    requested_gpu: i < 15 ? 16 : 8,
    waiting_gpu: i < 15 ? 0 : 8,
    wait_check:
      i < 15
        ? null
        : {
            state: "pool",
            comparisons: [
              {
                resource: "queue_gpu",
                needed: 8,
                remaining: 160,
                shortfall: 0,
              },
              { resource: "pool_gpu", needed: 8, remaining: 6, shortfall: 2 },
              {
                resource: "whole_nodes",
                needed: 1,
                remaining: 0,
                shortfall: 1,
              },
              { resource: "cpu", needed: 112, remaining: 2000, shortfall: 0 },
              {
                resource: "memory",
                needed: 960,
                remaining: 17000,
                shortfall: 0,
              },
            ],
          },
    nodes: ["node-1"],
    issues:
      i === 0
        ? [
            "每节点申请 240 CPU，上限 224 CPU",
            "每节点申请 2048 GiB 内存，上限 1920 GiB",
          ]
        : i === 2
          ? ["历史算力指标低于或等于阈值"]
          : [],
    resource_violation: i === 0,
    limit_violation: i === 0,
    runtime_hours: i < 15 ? 1.3 : null,
  }));
  const points = Array.from({ length: 60 }, (_, i) => ({
    ts: Math.floor(now / 1000) - (59 - i) * 60,
    gpu: 180 + i,
    waiting: 40,
    util: 55 + i / 5,
    power: 40000,
  }));
  const stats = { hours: 210, peak: 240, utilization: 64, max_wait: 130 };
  if (path === "/dashboard")
    return {
      queue: "demo-pt",
      queues: {
        elastic: {
          cluster: "demo",
          name: "pt",
          cpu: { total: 5600, allocated: 3360, remaining: 2240 },
          memory: { total: 48000, allocated: 28800, remaining: 19200 },
          gpu: { total: 400, allocated: 240, remaining: 160 },
          complete: true,
          running: 15,
          waiting: 5,
          violations: 1,
        },
        spot: {
          cluster: "cpu",
          name: "spot",
          cpu: { total: 160, allocated: 64, remaining: 96 },
          memory: { total: 320, allocated: 192, remaining: 128 },
          gpu: null,
          complete: true,
          running: 8,
          waiting: 0,
          violations: 0,
          fits: 5,
          standard_cpu: 8,
          standard_memory: 24,
        },
      },
      snapshot_id: "demo",
      planning: {
        standard_gpu: 141,
        total_standard_gpu: 392,
        constraints: ["memory"],
        usable_whole: 0,
        blocked_nodes: 0,
        tiers: [1, 2, 4, 8].map((gpu) => ({
          gpu,
          cpu: gpu * 14,
          memory_gib: gpu * 120,
          machine_type: "example.gpu",
          queue_nodes: Math.floor(141 / gpu),
          pool_nodes: gpu <= 2 ? 3 : 0,
          gpu_nodes: gpu <= 2 ? 3 : 0,
          fits: gpu <= 2 ? 3 : 0,
          limits: ["pool"],
        })),
      },
      training_tiers: [1, 2, 4, 8].map((gpu) => ({
        machine_type: "example.gpu",
        gpu,
        cpu: gpu * 14,
        memory_gib: gpu * 120,
      })),
      generated_at: new Date().toISOString(),
      interval_s: 60,
      capacity: {
        total_gpu: 400,
        allocated_gpu: 240,
        remaining_gpu: 160,
        remaining_cpu: 2000,
        remaining_memory_gib: 17000,
        pool: {
          total_gpu: 2000,
          remaining_gpu: 6,
          nodes: 250,
          eligible_nodes: 250,
          allocated_gpu: 1994,
          unallocated_gpu: 6,
          fragmented_nodes: 3,
          fragmented_gpu: 6,
          excluded_nodes: 0,
          busy_nodes: 247,
          whole_nodes: 0,
          gpu_per_node: 8,
          oversubscription_ratio: 1.1,
          quota_total_gpu: 2200,
          quota_remaining_gpu: 100,
        },
        waiting_gpu: 40,
        attributed_gpu: 240,
      },
      pending_complete: true,
      groups,
      users,
      tasks,
      telemetry,
      warnings: [],
      alerts: [
        {
          subject_type: "workload",
          subject: "task0",
          severity: "error",
          code: "resource.training.cpu_ratio",
          message: "每节点申请 240 CPU，上限 224 CPU",
        },
        {
          subject_type: "workload",
          subject: "task0",
          severity: "error",
          code: "resource.training.memory_ratio",
          message: "每节点申请 2048 GiB 内存，上限 1920 GiB",
        },
        {
          subject_type: "workload",
          subject: "task2",
          severity: "error",
          code: "utilization.low_gpu_activity",
          message: "historical GPU compute is at or below its limit",
        },
      ],
      min_wait_minutes: 10,
      min_jobs: 1,
    };
  if (path.startsWith("/history"))
    return {
      points: points.map((p) => ({
        generated_at: new Date(p.ts * 1000).toISOString(),
        allocated_gpu: p.gpu,
      })),
    };
  if (path.startsWith("/resource-usage"))
    return {
      first: points[0].ts,
      since: points[0].ts,
      covered_seconds: 3600,
      partial_samples: 0,
      mean_wait: 600,
      max_wait: 1450,
      points: points.map((p, i) => ({
        ...p,
        cpu: 48 + (i % 16),
        memory: 180 + (i % 25),
        machines: 8,
        queued: i % 5,
        violations: 1,
      })),
      hours: {
        gpu: 210,
        cpu: 56,
        memory: 190,
        machines: 8,
        queued: 2,
        violations: 1,
      },
      average: {
        gpu: 210,
        cpu: 56,
        memory: 190,
        machines: 8,
        queued: 2,
        violations: 1,
        util: 61,
      },
      peak: {
        gpu: 239,
        cpu: 63,
        memory: 204,
        machines: 8,
        queued: 4,
        violations: 1,
      },
    };
  if (path.startsWith("/analytics"))
    return {
      points,
      users: users.map((u) => ({ ...stats, name: u.user })),
      groups: groups.map((g) => ({ ...stats, name: g.group })),
      totals: stats,
      covered_seconds: 3600,
      first: points[0].ts,
      queue_since: points[0].ts - 3600,
      breakdown_since: points[0].ts,
      last: points.at(-1)!.ts,
      partial_samples: 0,
      wait_distribution: [3, 2, 1, 0],
    };
  if (path.startsWith("/task/"))
    return {
      ...tasks.find((t) => t.workload_id === url.pathname.split("/").pop()),
      placements: [],
      events: [],
      gpus: [],
    };
  return { enabled: false };
}
