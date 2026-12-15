# Pinned WizLoops format (v1)

This folder and three files beside it are an exact copy of the WizLoops
loop file format. They are pinned from `openwizdev/WizLoops` at commit
`c7c2ed434dd984d3e984df2a45eb66d43bcdf759`, the WL9 merge (WizLoops pull
request 28). WizLoops owns the format and the Cloudroom adapter rules;
OpenWiz owns the code that reads and applies them. OpenWiz never edits
these files in place: it changes them only by pinning a later WizLoops
commit, and replaces this record in the same change.

| Pinned here | WizLoops path at that commit |
| --- | --- |
| [`contracts/wizloops-loop.v1.md`](../../wizloops-loop.v1.md) | `format/loop.v1.md` |
| [`contracts/wizloops-loop.v1.schema.json`](../../wizloops-loop.v1.schema.json) | `format/loop.v1.schema.json` |
| [`contracts/wizloops-cloudroom.v1.md`](../../wizloops-cloudroom.v1.md) | `adapters/cloudroom.v1.md` |
| `contracts/fixtures/wizloops/` (everything but this README) | `format/fixtures/` |
| [`contracts/wizloops-github-actions.v1.md`](../../wizloops-github-actions.v1.md) | `adapters/github-actions.v1.md` (at `16482007286b6bc34697fc380130d834f4731f79`) |
| `contracts/fixtures/wizloops/github-actions/` | `adapters/fixtures/github-actions/` (at `16482007286b6bc34697fc380130d834f4731f79`) |

The pinned files keep their relative links as WizLoops wrote them. In
`wizloops-loop.v1.md`, `loop.v1.schema.json` means
`wizloops-loop.v1.schema.json` here, and `fixtures/` means this folder. In
`wizloops-cloudroom.v1.md`, `../format/loop.v1.md` means
`wizloops-loop.v1.md`, and `../format/fixtures/valid/` means `valid/` here.

The T3 runner contract, rules and fixtures are pinned from `openwizdev/WizLoops`
at commit `8bd97456d8da3cd188ef35fceac39ba1c4979959` (pull request 62):

| Pinned here | WizLoops path at that commit |
| --- | --- |
| [`contracts/wizloops-runner.v1.md`](../../wizloops-runner.v1.md) | `adapters/runner.v1.md` |
| [`contracts/wizloops-t3.v1.md`](../../wizloops-t3.v1.md) | `adapters/t3.v1.md` |
| `contracts/fixtures/wizloops/t3/` | `adapters/fixtures/t3/` |

The cron and systemd runner rules and fixtures are pinned from `openwizdev/WizLoops`
at commit `24c4b419f746c9c1b1d0142d15c6aba8b69620c9`:

| Pinned here | WizLoops path at that commit |
| --- | --- |
| [`contracts/wizloops-cron.v1.md`](../../wizloops-cron.v1.md) | `adapters/cron.v1.md` |
| `contracts/fixtures/wizloops/cron/` | `adapters/fixtures/cron/` (`cases.json` and `example.md`) |

The check scripts keep their executable mode. `invalid/crlf.md` keeps its
carriage returns: it is the format's `encoding` fixture.

## Byte-for-byte record

The SHA-256 of every pinned file was taken from the WizLoops checkout at
that commit. To check it from the repository's root, run
`sed -n '/^```sha256/,/^```$/p' contracts/fixtures/wizloops/README.md | sed '1d;$d' | sha256sum -c`.
The CLI's tests (`crates/cli/src/loop_files.rs`) read this block and check
that it covers every file here, with none missing or extra.

```sha256
40cecece365e1c192d80d50a5e02a2c018801a4029c615814a59d2e4ae35858b  contracts/wizloops-loop.v1.md
bd81f810ed67cb8e3a2f43da3d65838a84b8e064da000e1044d434f583e060ee  contracts/wizloops-loop.v1.schema.json
eba8a969d5ab4bfe085fe3d103ba630a60c14c341c5b4e7926f03d98f13245d6  contracts/wizloops-cloudroom.v1.md
484ea03b955240a16dc8934857de26c3e153bc2a3a2b63472ce56241d92ecf67  contracts/fixtures/wizloops/catalog/all-secrets.md
0d121a92788cd8100bb8d8581e2c85f544f9a5e8f707d1049b11764e3cf2523c  contracts/fixtures/wizloops/expected.json
d0be86b4569fb8ec34d3eaebea9a6ea0ecaed89edfb681984fa9340feb6af90b  contracts/fixtures/wizloops/invalid-folder/duplicate-id/a.md
d0be86b4569fb8ec34d3eaebea9a6ea0ecaed89edfb681984fa9340feb6af90b  contracts/fixtures/wizloops/invalid-folder/duplicate-id/b.md
23dc80f932e5d8f6d20f5b7052cc062bd159022865b5acf0a043aece88007f55  contracts/fixtures/wizloops/invalid/agent-space.md
3ccdf42d627fe96e766db0a7a23f5514ae68b8620cf4b4a7bba3be712a4d7a14  contracts/fixtures/wizloops/invalid/at-no-offset.md
0f0791e2004513fedb43a4f2d3532de6f7d0c947768a0a04452f74dac54fa6ea  contracts/fixtures/wizloops/invalid/bad-id.md
3cf2ff8fe840958a67ebd6ae02ebecb9d522838396615e9242217416cd0f0042  contracts/fixtures/wizloops/invalid/bad-param-name.md
65c293823609d754942ea2f2bef59bc22c0e9dcd4a5324f90381830a59e98369  contracts/fixtures/wizloops/invalid/bad-placeholder.md
569b8f442ea6c0032f7f6ef2fc0adf7ce4484ab390e01a068a42ed914d1c174b  contracts/fixtures/wizloops/invalid/bad-thread.md
df8e7bac63026e63e4daf702274c7c330c95f5ddf81ae21d90e4d08371ad78db  contracts/fixtures/wizloops/invalid/bad-timezone.md
e64f1dfaa2651ce6f01a0b4381592b465280a1b406e27e23e20d5fc13a229b96  contracts/fixtures/wizloops/invalid/blank-line.md
7557b95e724d19812bfe15aca0c36a73d81394b0df8513d1e525e9ff95944830  contracts/fixtures/wizloops/invalid/blank-name.md
04aaba265d4bdf6b5f8e7652d648f4029899562d57b73045d771b05246a5d7eb  contracts/fixtures/wizloops/invalid/check-missing.md
af0b724b092355099d930cb2fd88e455ec32f04bf935affebcff3652f3b7ff5b  contracts/fixtures/wizloops/invalid/check-parent.md
9082908834f8d9e20e2a9bc6ec557a6ca734db552338fc497c15c76a46033bd6  contracts/fixtures/wizloops/invalid/comment-line.md
e2ff08c32dca0fd338329aff6c6f1bb666adae35e95bdd0aa8485cb4f8204301  contracts/fixtures/wizloops/invalid/crlf.md
b64d6e78386dec19c075f6b8d0930d4346aea9d362fbeb6d0b1e40486ba233ad  contracts/fixtures/wizloops/invalid/cron-names.md
7d558640670448b9484bc1bdb774052fe3d96a7e58e44aa629ef8630e844919e  contracts/fixtures/wizloops/invalid/cron-out-of-range.md
aee4754288228e461e7e7c7a1bf81c465fc51c7d9ab9ed909bd3fb0a42abe28c  contracts/fixtures/wizloops/invalid/cron-six-fields.md
b93480e07a9213d7f992271cbd226677d491f815a4bc9184c2797cf352a7bd90  contracts/fixtures/wizloops/invalid/duplicate-key.md
e907e3e6d48180fd197beba7774cbcf15c85d5188b14578e2842a2e6d768d891  contracts/fixtures/wizloops/invalid/duplicate-nested-key.md
f3d6759f2129046198f8ef03f9aefb65570f1d39828009f521e9bb94e957b6fb  contracts/fixtures/wizloops/invalid/duplicate-secret.md
11c9f6938ba8240a192402ce4bbb0a68ca92748728428727645a44ed3e54d47f  contracts/fixtures/wizloops/invalid/empty-body.md
59e4342591f944b78cd7514c94e06b08b51d2abd54d86bc9a1bae7bbf80e7a07  contracts/fixtures/wizloops/invalid/in-seconds.md
54c9a778d5a0c963f6bbbb51b630da6ac9856431de10bcb8d2f325ca5c1d6075  contracts/fixtures/wizloops/invalid/missing-thread.md
b7259aa30a5a5883afbe96a5c145198fb8569e48bf328dbaaf49bd470d62ded1  contracts/fixtures/wizloops/invalid/missing-timezone.md
dbe4fea7cbd56fdb88be17a823c143e6b76b59f197397673e5384a98acf5e701  contracts/fixtures/wizloops/invalid/multiline-param.md
1e3bc249b57cdb7dff0a9e8d67303f202844db1e5b9ff50cac54f28ecf64087c  contracts/fixtures/wizloops/invalid/no-frontmatter.md
b353b774c9431f644effc91805971f20aab4f4f2d1dfb2b6bd900e9846720705  contracts/fixtures/wizloops/invalid/no-space.md
fe919c2cb2ab76da361ba7d32444a5167c5333b9a8fce41884cd770a7b70c0f7  contracts/fixtures/wizloops/invalid/null-check.md
90cafdae1b99598037f7d347c4f22abc086f586fe5126233ea3ce98a058a8f88  contracts/fixtures/wizloops/invalid/param-float.md
6866475d47fc21f7bdc3a79ead505d13de5f09de722eaf03f2d7c7993f662516  contracts/fixtures/wizloops/invalid/param-in-check.md
33c282d905b65d392fb04561ff54f52162a6402bc43b211a8980bf38f002fa1d  contracts/fixtures/wizloops/invalid/param-in-check/check.sh
72a031a29f81dc9fcb0fe9e6926339d6ab6b3e26567d76ccf5da62e2974f6ced  contracts/fixtures/wizloops/invalid/priority-five.md
0aa768938d973bb3c5072d0ec41b5b764399dc7197ea48a8c7902177a6908d8e  contracts/fixtures/wizloops/invalid/priority-float.md
8bc57eac32573faac0b0a301f6e359cc5f43c5eb2460e4c7d3886672cd4c14da  contracts/fixtures/wizloops/invalid/priority-string.md
2f8f90273e2e746cddbb65d1bef7b6fd01264caae55dfef8f7e016f2a9fb982f  contracts/fixtures/wizloops/invalid/same-thread-secrets.md
c9d437ffcdf5f5e173b9e940ee4fc27fd5ed63b14e258ed0440371a7b2d86c1e  contracts/fixtures/wizloops/invalid/secrets-all.md
25761f4bcec7ce9c6ee6685d95943cfa2d39064269dc875b6896d3b4d3597aff  contracts/fixtures/wizloops/invalid/secrets-none-string.md
47674f5b0202dbbd79da7c86ab67296dc0b83f2d45ba9a3ee54ee6e213fb7ceb  contracts/fixtures/wizloops/invalid/timeout-too-long.md
3c632f8ba31411dcf35c53d8aeb402e649bb76b00ec5d9eb05f3976edca9d3bb  contracts/fixtures/wizloops/invalid/timeout-too-long/check.sh
6b228a38e907078bb0bc5a9159260a15ac32b105b213f0e7d753cdf446ab1781  contracts/fixtures/wizloops/invalid/timezone-only.md
a2c34fb36b89e4c6c53f3b3d2eb94c7d35b09fabac2ac86b5483f49563f6b161  contracts/fixtures/wizloops/invalid/two-triggers.md
0da754c7b7760b492adb3755724e35af4933bddf2e10416b72a0563d23313c90  contracts/fixtures/wizloops/invalid/unclosed.md
d62b2f94834bf7eea7615b8fef33b5b8a3af6e922e5957826ad457c47add8ac9  contracts/fixtures/wizloops/invalid/undeclared-param-check.md
ba976056f94cc42774c79340e3739cbf26a4bfbd71037c0e6c1fe3f0cfb9c839  contracts/fixtures/wizloops/invalid/undeclared-param-check/check.sh
ad8cbd1e64c54969d52ca96838172abb1f20f1410e58cb8d4a2e8f32aac694cc  contracts/fixtures/wizloops/invalid/undeclared-param-env.md
111408b803f65d90f2ab327d74c567ac8876be1969b4be70b44ae033dbcda505  contracts/fixtures/wizloops/invalid/undeclared-param-env/check.sh
73386819718257847aa1496bb05e04415c37f26bc75b239074b0bbc680c61841  contracts/fixtures/wizloops/invalid/undeclared-param.md
43fdcd34c972c5d0f9bbc69043e17709c0d993525bcc9ed6da029b8e0860f622  contracts/fixtures/wizloops/invalid/unknown-agent-key.md
85cda9c6355dd3a75e14fae3edbdf42e34bcfa549d40ca28140cb10d760a0870  contracts/fixtures/wizloops/invalid/unknown-field.md
03c25f79ff0659ecf64805ab271dcb861166e235a5ed46fcce3256864abc861f  contracts/fixtures/wizloops/invalid/unquoted-string.md
00004221946eca94466d51c792be8992ff90188754c65f25ba4453cc32599218  contracts/fixtures/wizloops/invalid/unused-param.md
6ef71b04872c40847b4578918005b3f7caf419ae9f48ec74a575200e0aaac684  contracts/fixtures/wizloops/invalid/webhook-false.md
7d766e433c1374217cd1fc7392fa56faf8dfe3deeaf43261f4d050a24d6cf2e9  contracts/fixtures/wizloops/valid/all-secrets-new.md
250b71d207572f7631668c083c974cb01db0815333064d42cf346ddbf56a43cc  contracts/fixtures/wizloops/valid/all-secrets-same.md
0f88715372bbe4d355f12a816316935a0e38fbf266dd212942bb2396fcae93a3  contracts/fixtures/wizloops/valid/at-same.md
cda822c3a2a7d03fcb229f149e6dec3558a8ef7d17acd73851299c9c9278d177  contracts/fixtures/wizloops/valid/cron-check.md
81986e39dc623267dae9a87a2237fc9b05c1174a85a46714d0c2f9ba844b2648  contracts/fixtures/wizloops/valid/cron-check/check.sh
b5cd05aa5e70b48604f872fddedeaf14416f245158a28c6c94fccb13d0981eca  contracts/fixtures/wizloops/valid/fast-no-check.md
5eff4ca38129f0f6238864ce97917d9a4561e761b62e5dfac29c028daaa7e011  contracts/fixtures/wizloops/valid/in-same.md
5153c2756c196167eb1b6d87f0b79003f87fb46113dfd10a94dcecba529a1a9c  contracts/fixtures/wizloops/valid/long-check.md
3c632f8ba31411dcf35c53d8aeb402e649bb76b00ec5d9eb05f3976edca9d3bb  contracts/fixtures/wizloops/valid/long-check/check.sh
2309e5ee5aa5c049a8fe5873df265e237fdc9c91b92e03fd7999f66c5715bd39  contracts/fixtures/wizloops/valid/params-env.md
4cb8f169bd1157beebc92a9e18593d7a4ebcf7152790db3dff8bcc18345c7fe6  contracts/fixtures/wizloops/valid/params-env/check.sh
5563b5bcaa8169a1da666179f0e5b690d5be51715826225ceb6c32fd5cfd43bb  contracts/fixtures/wizloops/valid/python-check.md
40dc9949e88e818e02975ac63caf6ba72ae7e711786c9482e92314d0c4887b18  contracts/fixtures/wizloops/valid/python-check/check.py
659a637362376dfc1af53a31e6dda5d6733005dda371f1ea18e3323696a1f56f  contracts/fixtures/wizloops/valid/same-thread-agent.md
3c632f8ba31411dcf35c53d8aeb402e649bb76b00ec5d9eb05f3976edca9d3bb  contracts/fixtures/wizloops/valid/same-thread-agent/check.sh
6cf72fe9e18007672c03b198da7e7113c9d892dfd16ddb4dc6215f11d2f453a0  contracts/fixtures/wizloops/valid/script-only.md
09fe0ef81e9c468f1b88cfd2c4561e75106a16459f6aa333b5014155632ea51f  contracts/fixtures/wizloops/valid/script-only/check.sh
1ba6b804d14a45799f4c69233b55b5f2b9788cb574759bedcab75258330ba546  contracts/fixtures/wizloops/valid/short-check.md
3c632f8ba31411dcf35c53d8aeb402e649bb76b00ec5d9eb05f3976edca9d3bb  contracts/fixtures/wizloops/valid/short-check/check.sh
b4852d94b416aa69647f18f513eb616ad9d2d62009773ebc04cbbd2373f8ad96  contracts/fixtures/wizloops/valid/webhook-new.md
04503e194e530ac97077294ccbcdd05d39237fad6e6dd9204cf54320467b2342  contracts/wizloops-runner.v1.md
ed3474e0cd86c4b0f6ed329569431ce64725fb16787767cbb62beb897a90baeb  contracts/wizloops-t3.v1.md
3ca75482f6c9934a41912a657f0c2faf304a02622ba7c00180f0a7ad7e2c91d8  contracts/fixtures/wizloops/t3/at-past.json
d87f56212bdb7bc7ad84debb38da74a4bdcd3cd348f44edca74538e478d533e2  contracts/fixtures/wizloops/t3/at-past.md
28d3b9e880a77975493dc7e359144c0295a4f694cfe0af4f928c22307bc5c320  contracts/fixtures/wizloops/t3/check-start/check.sh
3b73ae73bdc47db352716184a7e7cf1c9241a6875fa44c617c42a3fcf0195c73  contracts/fixtures/wizloops/t3/check-start.json
711da5c64fd7d71c2eb47e2d8e4aba7d67ed31b75b0f5ee203a3412096ebea65  contracts/fixtures/wizloops/t3/check-start.md
c778475d4a13be06c3ee29c36d1256e4b9758fd0c7f8064d58bb11da6e689c9c  contracts/fixtures/wizloops/t3/cron-monthly.json
d5b1b6654ed36fbc6dc591027ad4582a7d9b458a6ad905fae244b2625fa87522  contracts/fixtures/wizloops/t3/cron-monthly.md
c778475d4a13be06c3ee29c36d1256e4b9758fd0c7f8064d58bb11da6e689c9c  contracts/fixtures/wizloops/t3/cron-uneven-step.json
73a95492634dcc7d021a10733cd65ccb60e0b1ab8e02de8c13f6c0d7ec8be44a  contracts/fixtures/wizloops/t3/cron-uneven-step.md
2971e566f28525eceacf2024680daa8f4516561bd763e8700d6916a50f929e0d  contracts/fixtures/wizloops/t3/duplicate-marker.json
3c78ebea4adcf4cb63ad0ec74b37b7fb8a4054badc56a9f9568479a3cb08ed70  contracts/fixtures/wizloops/t3/duplicate-marker.md
548f07d4365edc5592df802b5b8218e4f5f5499b51709b4775c749da4de24f9a  contracts/fixtures/wizloops/t3/export-hand-edited.json
d927c100335356b03adee7d8dc710dc9955c324749ae804116eda6d8b2044921  contracts/fixtures/wizloops/t3/fixed-time-daily/check.sh
772c737875a75a3f6952420850ce8cdc4a209cae53f20ef659709470480eb994  contracts/fixtures/wizloops/t3/fixed-time-daily.json
4bb22d2e3e41b32fb3a554c804bb84f3b05757c327da6792746eafaf956c01b8  contracts/fixtures/wizloops/t3/fixed-time-daily.md
11767ffac0ee2378dea2d5f1223da75065e4cf1d11752c4b058b57fe260759e1  contracts/fixtures/wizloops/t3/fixed-time-weekdays.json
956dc6f57074ab92995435ef686802e299d2d9e8030689b6831de648b1efc741  contracts/fixtures/wizloops/t3/fixed-time-weekdays.md
dee229aca461dfd7a169e27497151726eb5d987e632e69a43b19b9f3443f2715  contracts/fixtures/wizloops/t3/interval-hours.json
13c2942f5c2ddc5ffc4592e21362b795c12f0f2fb0d6157527deeb889091fa50  contracts/fixtures/wizloops/t3/interval-hours.md
d4af5b6c156c082a5a9bc0cafe7d00c99be51d459699d8d5dd303d9463935295  contracts/fixtures/wizloops/t3/interval-minutes/check.sh
92b271a2ab2820ea9a118c3dfb8ac5280bb468a1a88e3bf8df93d7fc322932b6  contracts/fixtures/wizloops/t3/interval-minutes.json
2fd8c098e47d0f2087853c8aeb72b11cb5c63cd3215382ea3907d2ee9f907be9  contracts/fixtures/wizloops/t3/interval-minutes.md
068dc145893c6d833e2d557068e0d5043bb1ac41b9a99745e75fb0988bd52c10  contracts/fixtures/wizloops/t3/once-at.json
5ef3c959a907cb6ea10721ae3fee74a24e1e0e7e904c5b11c0db679e26950617  contracts/fixtures/wizloops/t3/once-at.md
45309c1749705698450d84491ca7126fdb5267c274b7a3973f22d231845aacda  contracts/fixtures/wizloops/t3/once-in.json
e18748363edc4ec123173e381e32c44f9808b875262f7a7de2f552d7ec596f23  contracts/fixtures/wizloops/t3/once-in.md
56c11ae648d26f53ee9ebb2aad9ca4625fd0f23e9511568eb046674c1c7207dd  contracts/fixtures/wizloops/t3/provider-other.json
a87e6242a0f25ec1afd999927cffc63fb2944f82995708678e02e0873c24f82b  contracts/fixtures/wizloops/t3/provider-other.md
87880d7133fd866137864f445350039fd1fe367591780b99e271c786a0227611  contracts/fixtures/wizloops/t3/secrets-env.json
592e18c7612acf5150b930f935470349a0b1a8170c702f56fc23ff8ec69c6bec  contracts/fixtures/wizloops/t3/secrets-env.md
87880d7133fd866137864f445350039fd1fe367591780b99e271c786a0227611  contracts/fixtures/wizloops/t3/secrets-named.json
010f69933ec5c3880289f4bbcd3274b00bcaa521042a3b70eec6863f666cf8be  contracts/fixtures/wizloops/t3/secrets-named.md
4d4d579cd9e4af5dd659352cd23c91b193d3a05b603290e518f48b1a6aec2667  contracts/fixtures/wizloops/t3/server.json
c0188646469f34812615b255155b00b8424ed713a174786800bac53f54ca1042  contracts/fixtures/wizloops/t3/timezone-other.json
2d8afaf286d47f8a73ae0e05b5303d8f3ca26d781a9fc59889256b1a49c3841a  contracts/fixtures/wizloops/t3/timezone-other.md
816790b743dafbc1b450b60b2d290192050758cca70b93061e8f1e7a4047b19f  contracts/fixtures/wizloops/t3/unchanged.json
86e3ffff43f3fefcbf0d9799785d97c5ff535f72a850dd632d0fcd9b1c765148  contracts/fixtures/wizloops/t3/unchanged.md
aed9a73b2352c9667a6789effa3edb10e9c6bc5be71e90f9202be8fff5c095b2  contracts/fixtures/wizloops/t3/unmarked-match.json
020e74d23a1bf5b6416f7494bd56e1667d2aea542001e4a9278566e67902d368  contracts/fixtures/wizloops/t3/unmarked-match.md
08bc7d1ba7aa83fd6a6a476e55f0ec7aa8dc87817dd514fd9e9199ee497350aa  contracts/fixtures/wizloops/t3/update-managed.json
581f844f0ad851abdec8fd9e84894c57a276554e96fd3433160bd81f8b9dee31  contracts/fixtures/wizloops/t3/update-managed.md
19096ee6877b1be126862213d2e3c0440c5ecb3ceaef37af87453512b41551d8  contracts/fixtures/wizloops/t3/update-thread.json
504e31aa857bff178410d6a8d1c54aa441d413a4340db1ee73037c7b56bd36f6  contracts/fixtures/wizloops/t3/update-thread.md
cdd267c5c691f57e6c7f9685e42a860a6afadc497a7173177896541488218b05  contracts/fixtures/wizloops/t3/webhook-prompt.json
07f0256a63a30edb3b59502b02290745c8e899e51705db21b34f6e6d3e60bbf1  contracts/fixtures/wizloops/t3/webhook-prompt.md
e9ec93757780b0977f4e56b04f39b8eb5cdcaf12ffb677d59e0778f3e059b7e4  contracts/fixtures/wizloops/t3/webhook.json
fbd65dedd2aecf58958eb77bdd0989cde9ae0d639f797485a7f66f90631f6b53  contracts/fixtures/wizloops/t3/webhook.md
9ef447fea825117f5835ddebc50053415841b41d7d1638a8fdf87c35f6dc30c6  contracts/wizloops-github-actions.v1.md
75bcb75fcb2d0a1f327057c4fd7bf3d9baf6dc2880a0534ba22faa20513b4af0  contracts/fixtures/wizloops/github-actions/cases.json
8242baf61761f8886b40cd3af58d9825b949a34052d27e46fc1a9cbb6cf28ad3  contracts/fixtures/wizloops/github-actions/cron-check.yml
c934bbb07915b98014657d1e742722aec66c2a2a45ca5d0349487472572277a6  contracts/fixtures/wizloops/github-actions/example.md
678eee8928ab3ea5626a421e009512f75382ffbd5a749d459cabf5d856252476  contracts/fixtures/wizloops/github-actions/no-check.yml
f668b1c3e2f1c02f1f3fa249bb183172fc6cf72f878af48cdd3cd1d9602c2dc2  contracts/fixtures/wizloops/github-actions/single-number-step.yml
b88e998481d6878a7dafefa1150121497686771a6e10a7314d934a77888c16fa  contracts/fixtures/wizloops/github-actions/syn-digest/check.sh
1eb0d4b533e116f4dc0f54553a093d0482378d68ebca8f75a7c69655e31f6cd3  contracts/fixtures/wizloops/github-actions/wildcard-step-or.yml
a915d2f7419d1bc4a8d2cd780e56fee4b1ff483e3ddaf64e5549057671b35da8  contracts/wizloops-cron.v1.md
0e79812e7b1496fb0e3d9d5a37b9d3d5afde8da2e62e26fd7c357f3e693f2df2  contracts/fixtures/wizloops/cron/cases.json
2ea60270b4350da73449868b4f8cd9c19e020ccfceaef3f7989db7169105c451  contracts/fixtures/wizloops/cron/example.md
```
