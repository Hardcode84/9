# SPDX-License-Identifier: Apache-2.0
# Fixed x86-64 templates. The only variable fields are the object relocations.
# rdi = protected row, rsi = arena, rdx = guest frame, rcx = mask,
# 8(%rsp) = protected instance.
.text
.macro save
 push %rdi
 push %rsi
 push %rdx
 push %rcx
 sub $8,%rsp # Keep the caller stack aligned.
 mov %r11,%rdi
.endm
.macro restore
 add $8,%rsp
 pop %rcx
 pop %rdx
 pop %rsi
 pop %rdi
.endm

# A nonzero high word selects an exit.
.macro fault reason
 mov $\reason,%r11d
 shl $32,%r11
 mov $loc,%eax
 or %r11,%rax
 ret
.endm

# Clang's indirect-call type check reads eight bytes before an entry.
native_prefix:
 .quad 0

native_poll:
 mov 8(%rsp),%r11
 mov inst_interrupt(%r11),%eax
 or inst_callback(%r11),%rax
 jz 1f
 save
 call *inst_check(%rdi)
 restore
 test %rax,%rax
 jz 1f
 mov 8(%rsp),%r11
 mov %rdi,inst_row(%r11)
 mov %rdx,inst_base(%r11)
 lea 1f(%rip),%r10
 mov %r10,inst_pc(%r11)
 mov $loc,%r10d
 or %r10,%rax
 ret
1:
 endbr64

native_jump:
 jmp destination

native_false:
 test %rax,%rax
 jz destination

native_true:
 test %rax,%rax
 jnz destination

native_trap:
 fault 2

native_direct:
 lea slot(%rdi),%r10
 lea 1f(%rip),%r9
 mov $loc,%r11d
 jmp destination
1:
 endbr64

# A named import has a fixed binding index and a per-instance callback.
.macro named_import windows
 mov 8(%rsp),%r11
 mov $binding,%eax
 imul $bind_size,%rax,%rax
 add inst_bindings(%r11),%rax
 lea slot(%rdi),%r10
 movq $0,(%r10)
 save
 .if \windows
 lea inst_view(%rdi),%rdx
 movl $loc,view_site(%rdx)
 mov bind_user(%rax),%rcx
 lea 8(%r10),%r8
 mov $arity,%r9d
 # The alignment word above the home space holds the fifth argument.
 mov %r10,(%rsp)
 sub $32,%rsp
 call *bind_call(%rax)
 add $32,%rsp
 .else
 lea inst_view(%rdi),%rsi
 movl $loc,view_site(%rsi)
 mov bind_user(%rax),%rdi
 lea 8(%r10),%rdx
 mov $arity,%ecx
 mov %r10,%r8
 call *bind_call(%rax)
 .endif
 restore
 test %al,%al
 jnz 1f
 fault 6
1:
.endm
native_import_linux:
 named_import 0
native_import_windows:
 named_import 1

# Resolve the complete ID and signature before selecting host or guest entry.
native_invoke:
 lea slot(%rdi),%r10
 mov (%r10),%rax
 dec %rax
 cmp $count,%rax
 jb 1f
 fault 4
1:
 mov 8(%rsp),%r11
 imul $func_size,%rax,%rax
 add inst_functions(%r11),%rax
 cmpq $signature,func_signature(%rax)
 je 2f
 fault 5
2:
 cmpq $0,func_invoke(%rax)
 je 3f
 lea 4f(%rip),%r9
 mov func_invoke(%rax),%rax
 mov $loc,%r11d
 jmp *%rax
3:
 save
 mov %r10,%rsi
 mov $loc,%edx
 call *inst_service(%rdi)
 restore
 test %rax,%rax
 jz 5f
 ret
4:
 endbr64
 jmp destination
5:
# Only a host call falls through to the post-service poll.

# At guest entry r9 = continuation, r10 = result slot, r11d = source offset.
native_enter:
 endbr64
 mov 8(%rsp),%rax
 cmp inst_last(%rax),%rdi
 jae 1f
 mov $frame,%eax
 push %r11
 mov 16(%rsp),%r11
 add inst_limit(%r11),%rax
 pop %r11
 cmp %rax,%rdx
 jb 1f
 mov 8(%rsp),%rax
 add inst_stride(%rax),%rdi
 mov %r9,-24(%rdi)
 mov %rdx,-16(%rdi)
 mov %r10,-8(%rdi)
 mov $frame,%eax
 sub %rax,%rdx
 lea (%rsi,%rdx),%r11
 jmp 2f
1:
 mov $3,%eax
 shl $32,%rax
 or %r11,%rax
 ret
2:

.macro param suffix reg
native_param\suffix:
 mov source(%r10),%rax
 mov \reg,field(%r11)
.endm
param 1,%al
param 2,%ax
param 4,%eax
param 8,%rax

native_return:
 mov -24(%rdi),%r11
 test %r11,%r11
 jnz 1f
 xor %eax,%eax
 ret
1:
 mov (%rdi),%rax
 mov -8(%rdi),%r10
 mov %rax,(%r10)
 mov -16(%rdi),%rdx
 mov 8(%rsp),%rax
 sub inst_stride(%rax),%rdi
 jmp *%r11

# Shifts and division use the source width, even on a 64-bit machine.
native_rhs8:
 movsbq %r10b,%r10
native_rhs16:
 movswq %r10w,%r10
native_rhs32:
 movslq %r10d,%r10

.macro shift op
native_\op:
 cmp $bits,%r10
 jb 1f
 fault 7
1:
 push %rcx
 mov %r10d,%ecx
 \op %cl,%rax
 pop %rcx
.endm
shift shl
shift shr
shift sar

.macro divide op result signed
native_\op\()_\result:
 test %r10,%r10
 jz 1f
 .if \signed
 cmp $-1,%r10
 jne 2f
 push %rcx
 mov $bits,%ecx
 dec %ecx
 mov $-1,%r11
 shl %cl,%r11
 pop %rcx
 cmp %r11,%rax
 je 1f
 .endif
2:
 push %rdx
 .if \signed
 cqto
 .else
 xor %edx,%edx
 .endif
 \op %r10
 .ifc \result,rem
 mov %rdx,%rax
 .endif
 pop %rdx
 jmp 3f
1:
 fault 7
3:
.endm
divide idiv,quot,1
divide idiv,rem,1
divide div,quot,0
divide div,rem,0

native_widen:
 cvtss2sd %xmm0,%xmm0
native_narrow:
 cvtsd2ss %xmm0,%xmm0
native_truth:
 shl %rax
 setne %al
 movzbl %al,%eax

.macro integer_fp suffix
native_signed\suffix:
 cvtsi2\suffix\()q %rax,%xmm0
native_unsigned\suffix:
 test %rax,%rax
 jns 1f
 mov %rax,%r10
 and $1,%r10d
 shr %rax
 or %r10,%rax
 cvtsi2\suffix\()q %rax,%xmm0
 add\suffix %xmm0,%xmm0
 jmp 2f
1:
 cvtsi2\suffix\()q %rax,%xmm0
2:
.endm
integer_fp ss
integer_fp sd

# xmm0 holds binary64. rax holds the destination maximum.
native_to_signed:
 ucomisd %xmm0,%xmm0
 jp 1f
 movabs $0x43e0000000000000,%r11
 movq %r11,%xmm1
 ucomisd %xmm1,%xmm0
 jae 2f
 cvttsd2siq %xmm0,%r10
 cmp %rax,%r10
 cmovg %rax,%r10
 not %rax
 cmp %rax,%r10
 cmovge %r10,%rax
 jmp 2f
1:
 xor %eax,%eax
2:
native_to_unsigned:
 pxor %xmm1,%xmm1
 ucomisd %xmm1,%xmm0
 jbe 1f
 movabs $0x43e0000000000000,%r11
 movq %r11,%xmm1
 ucomisd %xmm1,%xmm0
 jb 2f
 subsd %xmm1,%xmm0
 ucomisd %xmm1,%xmm0
 jae 3f
 cvttsd2siq %xmm0,%r10
 bts $63,%r10
 jmp 4f
1:
 xor %eax,%eax
 jmp 3f
2:
 cvttsd2siq %xmm0,%r10
4:
 cmp %rax,%r10
 cmovb %r10,%rax
3:

# Forward copies. Rows and the arena are disjoint. In a row the destination
# starts at or below the source. The SysV direction flag stays clear.
.macro copy_bytes
 push %rsi
 push %rdi
 push %rcx
 mov %rax,%rsi
 mov %r10,%rdi
 mov $width,%ecx
 rep movsb
 pop %rcx
 pop %rdi
 pop %rsi
.endm
.macro arena_copy store,large
 and %rcx,%rax
 .if \large
 mov $limit,%r11d
 cmp %r11,%rax
 cmova %r11,%rax
 .endif
 .if \store
 lea (%rsi,%rax),%r10
 lea slot(%rdi),%rax
 .else
 add %rsi,%rax
 lea slot(%rdi),%r10
 .endif
 copy_bytes
.endm
native_read:
 arena_copy 0,0
native_write:
 arena_copy 1,0
native_read_large:
 arena_copy 0,1
native_write_large:
 arena_copy 1,1
native_copy:
 lea source(%rdi),%rax
 lea slot(%rdi),%r10
 copy_bytes
native_element:
 mov source(%rdi),%rax
 cmp $count,%rax
 jb 1f
 fault 8
1:
 imul $width,%rax,%rax
 lea slot(%rdi),%r10
 add %r10,%rax
 copy_bytes
script_text_end:
