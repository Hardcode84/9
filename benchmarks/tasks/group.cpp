// SPDX-License-Identifier: Apache-2.0

#include <cstddef>
#include <oneapi/tbb/global_control.h>
#include <oneapi/tbb/task_arena.h>
#include <oneapi/tbb/task_group.h>

int main(int argc, char **)
{
    constexpr std::size_t counts[] = {0, 1, 8, 128};
    constexpr int sizes = sizeof(counts) / sizeof(counts[0]);
    if (argc < 1 || argc > 8 * sizes) {
        return 1;
    }
    const std::size_t count = counts[(argc - 1) % sizes];
    const int width = 1 + (argc - 1) / sizes;
    const std::size_t rounds = 131072 / (count ? count : 1);
    using namespace oneapi::tbb;
    global_control limit(global_control::max_allowed_parallelism, width);
    task_arena arena(width);
    return arena.execute([&] {
        for (std::size_t round = 0; round < rounds; ++round) {
            task_group group;
            for (std::size_t i = 0; i < count; ++i) {
                group.run([i] { (void)i; });
            }
            if (group.wait() != complete) {
                return 1;
            }
        }
        return 0;
    });
}
