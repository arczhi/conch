JAVAC ?= javac
JAVA ?= java
OUT := build/classes

test:
	mkdir -p $(OUT)
	$(JAVAC) -encoding UTF-8 -d $(OUT) $$(find src/main/java -name '*.java')
	$(JAVA) -cp $(OUT) meridian.report.ReportTest

clean:
	rm -rf build

.PHONY: test clean
