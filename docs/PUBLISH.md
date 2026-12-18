# 首次发布到 GitHub

本项目使用[自定义非商业许可](../LICENSE)，请保留第三方声明，确认你有权发布代码、名称和图标。对外可写「TATA SIM 私人通信网关，源码公开，仅限非商业使用」。根据 [OSI 的定义](https://opensource.org/osd)，限制商业用途的项目不属于标准开源。不要再选择 MIT、Apache 或 GPL。

## 1　先保护发布身份

GitHub 会显示仓库所属账号和提交作者。希望与个人身份分开时，请使用不含个人资料的独立发布账号，检查头像、简介和公开邮箱。开启邮箱隐私，复制 GitHub 提供的 noreply 地址。参考 [GitHub 提交邮箱设置](https://docs.github.com/en/account-and-profile/how-tos/email-preferences/setting-your-commit-email-address)。

## 2　新建仓库

只解压本次发布的源码包到一个空目录。进入有 README.md、LICENSE 和 .gitignore 的 tata-sim 文件夹。运行 git rev-parse --show-toplevel，若显示已有仓库路径，换到仓库外重新解压。不要上传日常工作区、历史 ZIP 或私人部署副本。

在 GitHub 新建名为 tata-sim 的 **Private** 空仓库。不要自动生成 README、许可证或 .gitignore。使用新的提交历史，避免旧文件和提交信息随之公开。网页上传有[单次文件数量等限制](https://docs.github.com/en/repositories/working-with-files/managing-files/adding-a-file-to-a-repository)，建议用 Git 保留脚本权限。

## 3　检查再提交

以下命令在解压后的源码根目录逐条执行。替换邮箱与 ACCOUNT。作者设置仅影响当前仓库。

```sh
git init -b main
git config --local user.name "TATA SIM Contributors"
git config --local user.email "REPLACE_WITH_GITHUB_NOREPLY_ADDRESS"
git add -- .gitignore README.md LICENSE docs deploy ios mac server tools *.command
git diff --cached --name-only
git diff --cached --stat
git var GIT_AUTHOR_IDENT
git var GIT_COMMITTER_IDENT
```

确认作者、提交者和文件清单均无个人信息，再执行以下命令。切勿将令牌写入 URL。

```sh
git commit -m "Initial source release"
git log -1 --format=fuller
git remote add origin https://github.com/ACCOUNT/tata-sim.git
git push -u origin main
```

## 4　切换为公开

在 GitHub 检查文件树、许可证、作者和邮箱。确认无误后到仓库 Settings 的可见性设置，改为 Public。只分享这个新仓库。若要提供下载，可直接使用公开提交自动生成的源码压缩包。

## 5　后续维护

- 私有部署始终用 tools/configure_copy.py 在仓库外生成。更新时只合入通用代码。
- 每次检查 git diff --cached。不要上传真实域名、地址、用户名、号码、邮箱、SIM 标识、证书指纹、令牌、设备名单、密钥、短信、数据库、备份、App、日志和截图。
- 已经公开的密钥需撤销或轮换。只在新提交里删除内容仍可能留下旧版本。

## 本机测试

按 README 安装依赖，使用独立环境，不加载真实配置。

```sh
. .venv/bin/activate
(cd server && python -B -m unittest -q)
python -B tools/test_card_check.py -q
python -B tools/test_cloud.py -q
python -B tools/test_push.py -q
```

可选界面测试需要 Node.js 和 Chrome。以下命令在仓库外安装测试依赖。

```sh
TEST_DIR=$(mktemp -d)
npm install --prefix "$TEST_DIR" playwright
export NODE_PATH="$TEST_DIR/node_modules"
"$TEST_DIR/node_modules/.bin/playwright" install webkit
node tools/test-avatar.cjs
node tools/test-dialer.cjs
```
