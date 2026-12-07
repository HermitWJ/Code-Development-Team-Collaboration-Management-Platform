# Skill 发布包

`collab-deploy-skill.zip` 是给其他用户直接上传/解压使用的完整 Skill 包。

## 使用

```bash
unzip collab-deploy-skill.zip -d ~/.codebuddy/skills/
# 得到 ~/.codebuddy/skills/collab-deploy/
```

然后在服务器的 CodeBuddy 里说：

```text
用 collab-deploy 把协作平台装到这台机器上，并创建自部署流水线
```

## 重新生成

```bash
python deploy/scripts/build_skill_zip.py
```

zip 内固定时间戳，内容不变时不会产生二进制 diff。
