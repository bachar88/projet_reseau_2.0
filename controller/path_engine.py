import time

HYSTERESIS = 0.2
COOLDOWN = 5.0


class PathEngine:
    def __init__(self, topology, stats_monitor, metrics):
        self.topology = topology
        self.stats_monitor = stats_monitor
        self.metrics = metrics
        self._selected_at = {}

    def candidates(self, src, dst):
        paths = []

        def walk(node, path):
            if node == dst:
                paths.append(path)
                return
            for neighbor in sorted(self.topology.neighbors(node)):
                if neighbor not in path:
                    walk(neighbor, path + [neighbor])

        walk(src, [src])
        return paths

    def _score(self, path):
        residual = []
        for src, dst in zip(path, path[1:]):
            link = self.topology.links[(src, dst)]
            if link.capacity is None:
                return None
            rate = self.stats_monitor.link_rate(src, link.src_port)
            if rate is None:
                return None
            residual.append(max(0.0, link.capacity - rate))
        return min(residual) if residual else float('inf')

    def select(self, src, dst, current=None, force=False):
        paths = self.candidates(src, dst)
        if not paths:
            return None
        if current is not None and current not in paths:
            current = None
            force = True
        scored = [(self._score(path), path) for path in paths]
        usable = [(score, path) for score, path in scored if score is not None]
        if usable:
            best_score, best_path = max(
                usable, key=lambda item: (item[0], -len(item[1]), tuple(-n for n in item[1])))
        else:
            best_path = min(paths, key=lambda path: (len(path), path))
            best_score = None
        if current is None:
            return best_path
        if best_path == current:
            return current
        now = time.monotonic()
        key = (src, dst)
        if not force and now - self._selected_at.get(key, 0) < COOLDOWN:
            return current
        current_score = self._score(current)
        if current_score is None or best_score is None:
            return current
        improved = (best_score > current_score * (1 + HYSTERESIS)
                    if current_score > 0 else best_score > 0)
        if not improved:
            return current
        return best_path

    def record_selection(self, src, dst, path):
        self._selected_at[(src, dst)] = time.monotonic()
        self.metrics.log('path_selected', path=self.topology.path_name(path),
                         detail=f'src_dpid={src} dst_dpid={dst}')
