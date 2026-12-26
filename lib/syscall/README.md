<!-- SPDX-License-Identifier: Apache-2.0 -->

# Linux x86-64 system calls

Include [api.crs](api.crs) in the trusted provider sources. Call
`syscall6(number, a, b, c, d, e, f)`. Set unused arguments to zero.
The result is the raw kernel value. A negative error number leaves
libc `errno` unchanged.

Use only calls that return with the same stack and calling convention.
Keep all buffers valid for the full duration of kernel access. The caller
must meet the access and lifetime requirements of each operation.
See the [futex calls](../tasks/linux.crs) and the [editor startup code](../../examples/vim/start.crs).

## Compiler packages

The standard C, ASM, and LLVM packages include [register.crs](register.crs)
and one platform source. This provider selects the external link name
`crust_linux_x64_syscall6`. It checks every alias for seven `usize`
parameters and an `isize` result. It rejects a definition or a different
signature. It also rejects Windows and wasm32 targets.

[linux.crs](linux.crs) supplies the assembly body for ASM and C and the
LLVM IR body for LLVM. The assembly body follows the System V function
ABI on entry. It moves the fourth kernel argument to `r10` and reads the
sixth kernel argument from the stack. The LLVM body specifies the kernel
registers, side effects, and memory clobber.

All aliases in one output use the same local function. Different outputs
can have different function addresses. The seed evaluator uses ordinary
foreign symbol lookup. Use a native package to run this library.

Run `make check check-c check-llvm` to test all three packages. The
[ABI test](../../tests/syscall.crs) uses a nonzero file offset to check
the last argument.
